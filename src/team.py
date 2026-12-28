"""Set up the best model so far for live scoring: the graph model and LightGBM deciding together.

Usage: python src/team.py data/HI-Small_Trans.csv                     (needs: pip install lightgbm)
       python src/team.py data/HI-Small_Trans.csv --graph gnn_big     (the model that also learned from HI-Medium)
Run train_gnn.py or notebooks/train_on_kaggle.ipynb first. This trains only LightGBM and saves reports/team_lightgbm.txt and
reports/team_live.json, which live.py then uses. No existing model, alert or report is changed.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import torch
from sklearn.metrics import average_precision_score

from data import drop_thin_tail, load, time_split
from features import build
from graph import Preprocessor
from ledger import ROOT, TIME
from partner import mix
from train_baseline import best_f1_threshold, evaluate
from try_models import fit_lightgbm, saved_graph


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--graph", default="gnn", help="which graph model in reports/ to use")
    ap.add_argument("--reports", default=str(ROOT / "reports"))
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = ap.parse_args(argv)
    reports = Path(args.reports)

    print("Loading", args.csv, flush=True)
    df, _ = drop_thin_tail(load(args.csv))
    saved = json.loads((reports / f"{args.graph}.json").read_text())
    if saved["data"]["rows"] != len(df):
        raise SystemExit(f"reports/{args.graph}.json is from other data. Train it on this file first.")
    y = df["is_laundering"].to_numpy()
    train, val, test = time_split(df)
    X = build(df)

    print("Scoring with the graph model", flush=True)
    score = saved_graph(df, X, train, reports, args.device, args.graph)
    graph = {"val": score(val), "test": score(test)}
    del score
    print("Training LightGBM; this takes a few minutes", flush=True)
    model = fit_lightgbm(X, y, train, val)
    text = model.booster_.model_to_string()
    (reports / "team_lightgbm.txt").write_text(text)

    # The mix and the cut-off come from validation. Test data only reports the result.
    v, t = model.predict_proba(X[val])[:, 1], model.predict_proba(X[test])[:, 1]
    weight = max((0.25, 0.5, 0.75), key=lambda w: average_precision_score(y[val], mix(graph["val"], v, w)))
    cut = best_f1_threshold(y[val], mix(graph["val"], v, weight))
    pre = Preprocessor().fit(X.drop(columns=saved["settings"].get("drop", [])), train)
    result = evaluate(y[test], mix(graph["test"], t, weight), cut)
    (reports / "team_live.json").write_text(json.dumps({
        "cats": pre.cats, "vocab": pre.vocab, "mean": np.asarray(pre.mean).tolist(), "std": np.asarray(pre.std).tolist(),
        "settings": saved["settings"], "threshold": cut, "start": df["timestamp"][test].min().strftime(TIME),
        "graph": args.graph, "team": {"file": "team_lightgbm.txt", "graph_weight": weight}, "test": result}))
    print(f"Team on the test period: PR-AUC {result['pr_auc']:.3f}, {result['alerts']:,} alerts, {result['precision']:.0%} right, "
          f"{result['recall']:.0%} caught, {result['false_alarms']:,} false alarms")
    print("Saved. live.py will use the team from now on.")
    return result


if __name__ == "__main__":
    main()
