"""What the XGBoost baseline misses, and how much it leans on payment format.

Usage: python src/analyze_baseline.py data/HI-Small_Trans.csv
Run train_baseline.py first: this loads its saved model and threshold.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb

from data import drop_thin_tail, load, time_split
from features import build
from train_baseline import best_f1_threshold, evaluate, fit

ROOT = Path(__file__).resolve().parent.parent


def breakdown(groups, y, flag):
    """For each group: how much laundering there is, how much is caught, and the false alarms."""
    t = pd.DataFrame({"group": groups, "laundering": y, "alert": flag})
    t["caught"] = t["laundering"] & t["alert"]
    t["false_alarm"] = ~t["laundering"] & t["alert"]
    g = t.groupby("group", observed=True).agg(
        transactions=("laundering", "size"), laundering=("laundering", "sum"),
        caught=("caught", "sum"), alerts=("alert", "sum"), false_alarms=("false_alarm", "sum"))
    g["missed"] = g["laundering"] - g["caught"]
    g["laundering_rate"] = g["laundering"] / g["transactions"]
    g["recall"] = g["caught"] / g["laundering"].where(g["laundering"] > 0)
    g["share_of_missed"] = g["missed"] / max(int(g["missed"].sum()), 1)
    return g.sort_values("laundering", ascending=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--out", default=str(ROOT / "reports"))
    args = ap.parse_args()
    out = Path(args.out)
    saved = json.loads((out / "baseline.json").read_text())

    print("Loading", args.csv)
    df, _ = drop_thin_tail(load(args.csv))
    if saved["data"]["file"] != Path(args.csv).name or saved["data"]["rows"] != len(df):
        raise SystemExit("reports/baseline.json is from other data. Run train_baseline.py on this file first.")
    y = df["is_laundering"].to_numpy().astype(bool)
    train, val, test = time_split(df)
    X = build(df)

    model = xgb.XGBClassifier()
    model.load_model(out / "baseline_model.json")
    score = model.predict_proba(X[test])[:, 1]
    flag = score >= saved["threshold"]
    yt, Xt, dt = y[test], X[test], df[test]

    amount_band = pd.qcut(Xt["log_amount"], 5, labels=["smallest 20%", "20-40%", "40-60%", "60-80%", "largest 20%"])
    views = {
        "payment_format": Xt["payment_format"].astype(str),
        "amount_band": amount_band.astype(str),
        "currency_change": Xt["currency_change"].map({0: "same currency", 1: "currency changed"}),
        "same_bank": Xt["same_bank"].map({0: "different banks", 1: "same bank"}),
        "sender_history_24h": pd.cut(Xt["sender_sent_24h"], [-1, 0, 2, 10, np.inf],
                                     labels=["none", "1-2", "3-10", "over 10"]).astype(str),
        "receiver_got_24h": pd.cut(Xt["receiver_got_24h"], [-1, 0, 2, 10, np.inf],
                                   labels=["none", "1-2", "3-10", "over 10"]).astype(str),
        "same_pair_24h": pd.cut(Xt["pair_24h"], [-1, 0, np.inf], labels=["first time", "repeat"]).astype(str),
        "day": dt["timestamp"].dt.date.astype(str),
    }
    results = {"threshold": saved["threshold"], "breakdowns": {}}
    for name, groups in views.items():
        table = breakdown(groups.to_numpy(), yt, flag)
        results["breakdowns"][name] = json.loads(table.to_json(orient="index"))
        print(f"\n== {name} ==")
        print(table[["transactions", "laundering", "caught", "missed", "recall",
                     "share_of_missed", "false_alarms"]].to_string(float_format=lambda v: f"{v:.2f}"))

    # How far down the ranking the missed laundering sits.
    rank = pd.Series(score).rank(ascending=False, method="first").to_numpy()
    missed_rank = rank[yt & ~flag]
    results["missed_rank"] = {f"top_{k}": int((missed_rank <= k).sum()) for k in (2000, 5000, 20000, 100000)}
    results["missed_rank"]["missed"] = int(len(missed_rank))
    print("\nWhere the missed laundering ranks among", f"{len(yt):,}", "test transactions:")
    print(results["missed_rank"])

    # Is payment format a quirk? Check the laundering rate per format over time.
    rate = pd.DataFrame({"format": X["payment_format"].astype(str), "y": y,
                         "period": np.select([train, val], ["train", "validation"], "test")})
    by_period = rate.pivot_table(index="format", columns="period", values="y", aggfunc="mean")
    results["laundering_rate_by_format"] = json.loads(by_period.to_json(orient="index"))
    print("\nLaundering rate by payment format and period:")
    print(by_period[["train", "validation", "test"]].map(lambda v: f"{v:.3%}").to_string())

    print("\nRetraining without payment format")
    X2 = X.drop(columns=["payment_format"])
    m2 = fit(X2, y.astype(int), train, val, verbose=False)
    thr2 = best_f1_threshold(y[val], m2.predict_proba(X2[val])[:, 1])
    results["without_payment_format"] = evaluate(y[test].astype(int), m2.predict_proba(X2[test])[:, 1], thr2)
    results["without_payment_format"]["top_features"] = {
        k: float(v) for k, v in sorted(zip(X2.columns, m2.feature_importances_), key=lambda kv: -kv[1])}
    results["with_payment_format"] = saved["xgboost"]

    (out / "baseline_analysis.json").write_text(json.dumps(results, indent=2))
    for name in ("with_payment_format", "without_payment_format"):
        r = results[name]
        print(f"{name:24s} PR-AUC {r['pr_auc']:.4f} | precision {r['precision']:.1%} | "
              f"recall {r['recall']:.1%} | {r['false_alarms']:,} false alarms")
    print("Saved to", out / "baseline_analysis.json")


if __name__ == "__main__":
    main()
