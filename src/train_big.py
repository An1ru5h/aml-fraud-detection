"""Learn from IBM's bigger file first, then from yours, and test on the same period as before.

Made for a free Kaggle GPU: see notebooks/train_on_kaggle.ipynb.
Usage: python src/train_big.py HI-Medium_Trans.csv HI-Small_Trans.csv --out reports --hours 8

  1. Learn from the bigger file. It is a separate simulated world, about 6 times the size.
  2. Keep learning, more gently, from the training period of the small file.
The best moment of either step is chosen on the small file's validation period. Its test period is used once,
at the end, so the result can be compared directly with reports/gnn.json. Any payment that is in both files is
left out of step 1. The best model so far is saved after every round, so a stopped run is not lost.
"""
import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from sklearn.metrics import average_precision_score

from data import COLUMNS, drop_thin_tail, time_split
from features import build
from gnn import NeighbourhoodGNN
from graph import Preprocessor, TransactionGraph
from train_baseline import best_f1_threshold, evaluate

START = time.time()


def say(text):
    print(f"[{(time.time() - START) / 60:5.0f} min] {text}", flush=True)


def load_lean(path, chunk=2_000_000):
    """data.load for files that would not fit in memory: account names become numbers while reading.
    Returns the payments and a fingerprint of each, to spot payments that are in two files."""
    accounts, banks, parts, prints = {}, {}, [], []

    def number(values, seen):
        codes, names = pd.factorize(values)
        return np.fromiter((seen.setdefault(n, len(seen)) for n in names), "int32", len(names))[codes], codes, names

    for c in pd.read_csv(path, header=0, names=COLUMNS, chunksize=chunk, dtype={
            "from_bank": str, "to_bank": str, "from_account": str, "to_account": str, "receiving_currency": "category",
            "payment_currency": "category", "payment_format": "category", "is_laundering": "int8"}):
        out = pd.DataFrame({"timestamp": pd.to_datetime(c["timestamp"], format="%Y/%m/%d %H:%M")})
        mark = out["timestamp"].to_numpy("datetime64[m]").astype("uint64")
        for side, bank, account in (("sender", "from_bank", "from_account"), ("receiver", "to_bank", "to_account")):
            out[bank] = number(c[bank], banks)[0]
            out[side], codes, names = number(c[bank] + "_" + c[account], accounts)
            mark = mark * np.uint64(1099511628211) ^ pd.util.hash_array(np.asarray(names, dtype=object))[codes]
        mark = mark * np.uint64(1099511628211) ^ np.round(c["amount_paid"].to_numpy() * 100).astype("uint64")
        for col in ("amount_received", "receiving_currency", "amount_paid", "payment_currency", "payment_format", "is_laundering"):
            out[col] = c[col]
        parts.append(out)
        prints.append(mark)
    for col in ("receiving_currency", "payment_currency", "payment_format"):
        every = sorted(set().union(*(p[col].cat.categories for p in parts)))
        for p in parts:
            p[col] = p[col].cat.set_categories(every)
    df, prints = pd.concat(parts, ignore_index=True), np.concatenate(prints)
    order = np.argsort(df["timestamp"].to_numpy(), kind="stable")
    return df.iloc[order].reset_index(drop=True), prints[order]


def transform_lean(pre, X, chunk=2_000_000):
    done = [pre.transform(X.iloc[i:i + chunk]) for i in range(0, len(X), chunk)]
    return np.concatenate([n for n, _ in done]), np.concatenate([c for _, c in done])


@torch.no_grad()
def predict(model, graph, rows, batch=8192):
    model.eval()
    return torch.cat([torch.sigmoid(model(*graph.inputs(b))) for b in rows.split(batch)]).float().cpu().numpy()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("big")
    ap.add_argument("small")
    ap.add_argument("--out", default="reports")
    ap.add_argument("--name", default="gnn_big")
    ap.add_argument("--hours", type=float, default=8, help="stop training after about this long and keep the best")
    ap.add_argument("--round", type=int, default=4_000_000, help="payments between checks in step 1")
    ap.add_argument("--patience", type=int, default=5, help="stop a step after this many checks without improvement")
    ap.add_argument("--batch", type=int, default=2048)
    ap.add_argument("--k", type=int, default=16)
    ap.add_argument("--window-hours", type=int, default=24)
    ap.add_argument("--pos-weight", type=float, default=10.0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(args.seed)
    if args.device == "cpu":
        say("WARNING: no GPU found, so this will be very slow. On Kaggle, choose Accelerator: GPU T4 x2")

    # ---------- the small file: the same rows, features and split as train_gnn.py ----------
    say("Reading the small file")
    df, prints = load_lean(args.small)
    df, dropped = drop_thin_tail(df)
    prints = prints[:len(df)]
    y = df["is_laundering"].to_numpy()
    train, val, test = time_split(df)
    X = build(df)
    pre = Preprocessor().fit(X, train)
    small = TransactionGraph(df, *transform_lean(pre, X), k=args.k, window=60 * args.window_hours, device=args.device)
    rows = lambda mask: torch.as_tensor(np.flatnonzero(mask), device=args.device)
    train_rows, val_rows, test_rows = rows(train), rows(val), rows(test)
    y_small = torch.tensor(y, dtype=torch.float32, device=args.device)
    start = df["timestamp"][test].min().strftime("%Y-%m-%d %H:%M")
    data = {"file": Path(args.small).name, "rows": len(df), "laundering": int(y.sum()), "dropped_tail_rows": dropped,
            "test_rows": int(test.sum()), "test_laundering_rate": float(y[test].mean())}
    say(f"{len(df):,} payments, {y.sum():,} laundering")
    del df, X

    # ---------- the bigger file ----------
    say("Reading the bigger file; this takes a while")
    df, big_prints = load_lean(args.big)
    df, _ = drop_thin_tail(df)
    both = np.isin(big_prints[:len(df)], prints)
    y_big = df["is_laundering"].to_numpy()
    say(f"{len(df):,} payments, {y_big.sum():,} laundering; {both.sum():,} are also in the small file and won't be learned from")
    del big_prints, prints
    X = build(df)
    num, cat = transform_lean(pre, X)
    del X
    df = df[["timestamp", "sender", "receiver"]]
    big = TransactionGraph(df, num, cat, k=args.k, window=60 * args.window_hours, device=args.device)
    del df, num, cat
    big_rows = rows(~both)
    y_big = torch.tensor(y_big, dtype=torch.float32, device=args.device)

    # ---------- learning ----------
    model = NeighbourhoodGNN(small.num.shape[1], pre.cat_sizes).to(args.device)
    loss_fn = torch.nn.BCEWithLogitsLoss(pos_weight=torch.tensor(args.pos_weight, device=args.device))
    best, history = {"score": -1.0, "step": None}, []
    weights = out / f"{args.name}_model.pt"

    def learn(step, graph, labels, pool, per_round, lr, until):
        opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-5)
        own_best, stale, n, order, at = -1.0, 0, 0, pool[:0], 0
        while stale < args.patience and time.time() < until:
            n, began, total, seen = n + 1, time.time(), 0.0, 0
            model.train()
            while seen < per_round:
                if at >= len(order):  # every payment once, in a new order, before any is repeated
                    order, at = pool[torch.randperm(len(pool), device=pool.device)], 0
                b = order[at:at + args.batch]
                at += len(b)
                loss = loss_fn(model(*graph.inputs(b)), labels[b])
                opt.zero_grad()
                loss.backward()
                opt.step()
                total += loss.item() * len(b)
                seen += len(b)
                if time.time() > until:
                    break
            score = float(average_precision_score(y[val], predict(model, small, val_rows)))
            history.append({"step": step, "round": n, "loss": total / seen, "val_pr_auc": score})
            say(f"{step}, round {n}: loss {total / seen:.4f}, validation PR-AUC {score:.4f} ({time.time() - began:.0f}s)"
                + ("  <- best so far" if score > best["score"] else ""))
            stale = 0 if score > own_best else stale + 1
            own_best = max(own_best, score)
            if score > best["score"]:
                best.update(score=score, step=step)
                torch.save(model.state_dict(), weights)

    began = time.time()
    end = began + args.hours * 3600
    say("Step 1: learning from the bigger file")
    learn("bigger file", big, y_big, big_rows, min(args.round, len(big_rows)), 1e-3, began + 0.75 * args.hours * 3600)
    after_big = best["score"]
    model.load_state_dict(torch.load(weights, map_location=args.device))
    del big, y_big, big_rows
    say("Step 2: learning from the small file")
    learn("small file", small, y_small, train_rows, len(train_rows), 3e-4, end)
    model.load_state_dict(torch.load(weights, map_location=args.device))

    # ---------- the result ----------
    v, t = predict(model, small, val_rows), predict(model, small, test_rows)
    cut = best_f1_threshold(y[val], v)
    settings = {"k": args.k, "window_hours": args.window_hours, "drop": [], "batch": args.batch, "pos_weight": args.pos_weight,
                "seed": args.seed, "learned_first_from": Path(args.big).name}
    result = {"data": data, "settings": settings, "history": history, "threshold": cut, "best_step": best["step"],
              "validation_after_bigger_file_only": after_big, "gnn": evaluate(y[test], t, cut)}
    (out / f"{args.name}.json").write_text(json.dumps(result, indent=2))
    (out / f"{args.name}_live.json").write_text(json.dumps({  # what live.py needs: replay --name gnn_big
        "cats": pre.cats, "vocab": pre.vocab, "mean": np.asarray(pre.mean).tolist(), "std": np.asarray(pre.std).tolist(),
        "settings": settings, "threshold": cut, "start": start}))
    np.savez_compressed(out / f"{args.name}_scores.npz", val=v, test=t)
    g = result["gnn"]
    say("Finished")
    print(f"\n{'':22s}{'validation':>11s}{'test':>8s}{'right':>7s}{'caught':>8s}{'false alarms':>14s}\n"
          f"{'your graph model now':22s}{0.480:>11.3f}{0.435:>8.3f}{0.65:>7.0%}{0.40:>8.0%}{242:>14,}\n"
          f"{'this new one':22s}{best['score']:>11.3f}{g['pr_auc']:>8.3f}{g['precision']:>7.0%}{g['recall']:>8.0%}{g['false_alarms']:>14,}")
    print("\nChoose by the validation column. Files saved in", out)
    return result


if __name__ == "__main__":
    main()
