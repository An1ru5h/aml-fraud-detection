"""Train the graph neural network.  Usage: python src/train_gnn.py data/HI-Small_Trans.csv"""
import argparse
import copy
import json
import time
from pathlib import Path

import numpy as np
import torch
from sklearn.metrics import average_precision_score

from data import drop_thin_tail, load, time_split
from features import build
from gnn import NeighbourhoodGNN
from graph import Preprocessor, TransactionGraph
from train_baseline import best_f1_threshold, evaluate

ROOT = Path(__file__).resolve().parent.parent


@torch.no_grad()
def predict(model, graph, rows, batch):
    model.eval()
    idx = torch.as_tensor(np.flatnonzero(rows), device=graph.t.device)
    out = [torch.sigmoid(model(*graph.inputs(b))) for b in idx.split(batch)]
    return torch.cat(out).float().cpu().numpy()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--out", default=str(ROOT / "reports"))
    ap.add_argument("--epochs", type=int, default=20)
    ap.add_argument("--patience", type=int, default=3, help="stop after this many epochs without improvement")
    ap.add_argument("--batch", type=int, default=2048)
    ap.add_argument("--k", type=int, default=16, help="neighbours of each kind")
    ap.add_argument("--window-hours", type=int, default=24, help="how far back to look for neighbours")
    ap.add_argument("--pos-weight", type=float, default=10.0, help="extra weight on laundering rows")
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--drop", nargs="*", default=[], help="features to leave out, e.g. payment_format")
    ap.add_argument("--name", default="gnn", help="name of the results and model files")
    args = ap.parse_args(argv)
    if args.window_hours < 1:
        ap.error("--window-hours must be at least 1")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(args.seed)

    print("Loading", args.csv)
    df, dropped = drop_thin_tail(load(args.csv))
    y = df["is_laundering"].to_numpy()
    train, val, test = time_split(df)
    for name, mask in (("train", train), ("validation", val), ("test", test)):
        if y[mask].sum() == 0:
            raise SystemExit(f"No laundering rows in the {name} period, so it cannot be scored.")
    print(f"{len(df):,} transactions, {y.sum():,} laundering; device {args.device}")

    print("Building features and graph")
    X = build(df)
    amount = X["log_amount"].to_numpy()
    X = X.drop(columns=args.drop)
    pre = Preprocessor().fit(X, train)
    num, cat = pre.transform(X)
    graph = TransactionGraph(df, num, cat, k=args.k, window=60 * args.window_hours, device=args.device)
    del num, cat

    model = NeighbourhoodGNN(graph.num.shape[1], pre.cat_sizes).to(args.device)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-5)
    loss_fn = torch.nn.BCEWithLogitsLoss(pos_weight=torch.tensor(args.pos_weight, device=args.device))
    y_dev = torch.as_tensor(y, dtype=torch.float32, device=args.device)
    train_idx = torch.as_tensor(np.flatnonzero(train), device=args.device)

    print("Training")
    best, best_state, stale, history = -1.0, None, 0, []
    for epoch in range(1, args.epochs + 1):
        start, total = time.time(), 0.0
        model.train()
        for b in train_idx[torch.randperm(len(train_idx), device=args.device)].split(args.batch):
            loss = loss_fn(model(*graph.inputs(b)), y_dev[b])
            opt.zero_grad()
            loss.backward()
            opt.step()
            total += loss.item() * len(b)
        val_ap = float(average_precision_score(y[val], predict(model, graph, val, 4 * args.batch)))
        history.append({"epoch": epoch, "loss": total / len(train_idx), "val_pr_auc": val_ap})
        print(f"epoch {epoch:2d}  loss {total / len(train_idx):.4f}  "
              f"validation PR-AUC {val_ap:.4f}  ({time.time() - start:.0f}s)")
        if val_ap > best:
            best, best_state, stale = val_ap, copy.deepcopy(model.state_dict()), 0
        else:
            stale += 1
            if stale >= args.patience:
                break
    model.load_state_dict(best_state)

    # The threshold comes from validation. Test data is used once, for the final score.
    threshold = best_f1_threshold(y[val], predict(model, graph, val, 4 * args.batch))
    results = {
        "data": {"file": Path(args.csv).name, "rows": len(df), "laundering": int(y.sum()),
                 "dropped_tail_rows": dropped, "test_rows": int(test.sum()),
                 "test_laundering_rate": float(y[test].mean())},
        "settings": {k: v for k, v in vars(args).items() if k not in ("csv", "out")},
        "history": history,
        "threshold": threshold,
        "gnn": evaluate(y[test], predict(model, graph, test, 4 * args.batch), threshold),
        "rule_largest_amounts": evaluate(
            y[test], amount[test], best_f1_threshold(y[val], amount[val])),
    }
    # Same data and split as step 1, so its XGBoost score can sit alongside.
    baseline = out / "baseline.json"
    if baseline.exists():
        b = json.loads(baseline.read_text())
        if b["data"]["file"] == results["data"]["file"] and b["data"]["rows"] == len(df):
            if not args.drop:
                results["xgboost"] = b["xgboost"]
            elif args.drop == ["payment_format"] and (out / "baseline_analysis.json").exists():
                a = json.loads((out / "baseline_analysis.json").read_text())
                results["xgboost"] = a["without_payment_format"]
    (out / f"{args.name}.json").write_text(json.dumps(results, indent=2))
    torch.save(model.state_dict(), out / f"{args.name}_model.pt")

    print(f"\nTest period: {test.sum():,} rows. Random guessing would get PR-AUC "
          f"{y[test].mean():.4f}")
    for name in ("rule_largest_amounts", "xgboost", "gnn"):
        if name in results:
            r = results[name]
            print(f"{name:22s} PR-AUC {r['pr_auc']:.4f} | precision {r['precision']:.1%} | "
                  f"recall {r['recall']:.1%} | {r['false_alarms']:,} false alarms")
    print("Saved to", out)
    return results


if __name__ == "__main__":
    main()
