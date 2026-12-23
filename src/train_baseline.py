"""Train the XGBoost baseline.  Usage: python src/train_baseline.py data/HI-Small_Trans.csv"""
import argparse
import json
from pathlib import Path

import numpy as np
import xgboost as xgb
from sklearn.metrics import average_precision_score, precision_recall_curve

from data import drop_thin_tail, load, time_split
from features import build

ROOT = Path(__file__).resolve().parent.parent


def best_f1_threshold(y, score):
    p, r, thr = precision_recall_curve(y, score)
    f1 = 2 * p * r / np.maximum(p + r, 1e-12)
    return float(thr[np.argmax(f1[:-1])])


def evaluate(y, score, threshold):
    flag = score >= threshold
    caught, laundering = int(y[flag].sum()), int(y.sum())
    result = {
        "pr_auc": float(average_precision_score(y, score)),
        "alerts": int(flag.sum()),
        "caught": caught,
        "false_alarms": int(flag.sum()) - caught,
        "precision": caught / max(int(flag.sum()), 1),
        "recall": caught / laundering,
        "review_budget": {},
    }
    # If investigators can only read the top k alerts, how much do they find?
    order = np.argsort(-score, kind="stable")
    for k in (100, 500, 1000, 5000):
        if k <= len(y):
            hit = int(y[order[:k]].sum())
            result["review_budget"][k] = {"precision": hit / k, "recall": hit / laundering}
    return result


def fit(X, y, train, val, verbose=50):
    model = xgb.XGBClassifier(
        n_estimators=1000, learning_rate=0.05, max_depth=7, min_child_weight=5,
        subsample=0.8, colsample_bytree=0.8, tree_method="hist",
        enable_categorical=True, eval_metric="aucpr", early_stopping_rounds=50,
        random_state=42,
    )
    model.fit(X[train], y[train], eval_set=[(X[val], y[val])], verbose=verbose)
    return model


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--out", default=str(ROOT / "reports"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    print("Loading", args.csv)
    df, dropped = drop_thin_tail(load(args.csv))
    y = df["is_laundering"].to_numpy()
    print(f"{len(df):,} transactions, {y.sum():,} laundering ({y.mean():.3%}); "
          f"{dropped:,} dropped from thin final days")
    by_day = df.groupby(df["timestamp"].dt.date)["is_laundering"].agg(["size", "sum"])
    print(by_day.rename(columns={"size": "transactions", "sum": "laundering"}).to_string())

    train, val, test = time_split(df)
    for name, mask in (("train", train), ("validation", val), ("test", test)):
        if y[mask].sum() == 0:
            raise SystemExit(f"No laundering rows in the {name} period, so it cannot be scored.")

    print("Building features")
    X = build(df)
    print("Training")
    model = fit(X, y, train, val)

    # The threshold comes from validation. Test data is used once, for the final score.
    threshold = best_f1_threshold(y[val], model.predict_proba(X[val])[:, 1])
    amount = X["log_amount"].to_numpy()
    results = {
        "data": {"file": Path(args.csv).name, "rows": len(df), "laundering": int(y.sum()),
                 "dropped_tail_rows": dropped, "test_rows": int(test.sum()),
                 "test_laundering_rate": float(y[test].mean())},
        "threshold": threshold,
        "xgboost": evaluate(y[test], model.predict_proba(X[test])[:, 1], threshold),
        "rule_largest_amounts": evaluate(
            y[test], amount[test], best_f1_threshold(y[val], amount[val])),
        "top_features": {k: float(v) for k, v in sorted(
            zip(X.columns, model.feature_importances_), key=lambda kv: -kv[1])},
    }
    (out / "baseline.json").write_text(json.dumps(results, indent=2))
    model.save_model(out / "baseline_model.json")

    print(f"\nTest period: {test.sum():,} rows. Random guessing would get PR-AUC "
          f"{y[test].mean():.4f}")
    for name in ("rule_largest_amounts", "xgboost"):
        r = results[name]
        print(f"{name:22s} PR-AUC {r['pr_auc']:.4f} | precision {r['precision']:.1%} | "
              f"recall {r['recall']:.1%} | {r['false_alarms']:,} false alarms")
    print("Saved to", out)


if __name__ == "__main__":
    main()
