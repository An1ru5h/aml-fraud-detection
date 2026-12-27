"""Set up the best model so far for live scoring: the graph model and LightGBM deciding together.

Usage: python src/team.py data/HI-Small_Trans.csv      (needs: pip install lightgbm)
Run train_gnn.py first. This trains only LightGBM and saves reports/team_lightgbm.txt and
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
from train_baseline import best_f1_threshold, evaluate
from try_models import CATS, fit_lightgbm, mix, saved_graph


class Partner:
    """LightGBM's half of the team: takes the features and the graph model's scores, returns the team's."""

    def __init__(self, path, graph_weight):
        try:
            import lightgbm as lgb
        except ImportError:
            raise SystemExit("LightGBM is not installed. Run: pip install lightgbm") from None
        self.model = lgb.Booster(model_str=Path(path).read_text())
        self.names, self.weight = self.model.feature_name(), graph_weight

    def __call__(self, X, graph_scores):
        X = X[self.names].copy()
        for c in X.columns:  # the same types as in training
            X[c] = X[c].astype("category" if c in CATS else "float32")
        return mix(graph_scores, self.model.predict(X), self.weight)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--reports", default=str(ROOT / "reports"))
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = ap.parse_args(argv)
    reports = Path(args.reports)

    print("Loading", args.csv, flush=True)
    df, _ = drop_thin_tail(load(args.csv))
    saved = json.loads((reports / "gnn.json").read_text())
    if saved["data"]["rows"] != len(df):
        raise SystemExit("reports/gnn.json is from other data. Run train_gnn.py on this file first.")
    y = df["is_laundering"].to_numpy()
    train, val, test = time_split(df)
    X = build(df)

    print("Scoring with the graph model", flush=True)
    score = saved_graph(df, X, train, reports, args.device)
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
        "graph": "gnn", "team": {"file": "team_lightgbm.txt", "graph_weight": weight}, "test": result}))
    print(f"Team on the test period: PR-AUC {result['pr_auc']:.3f}, {result['alerts']:,} alerts, {result['precision']:.0%} right, "
          f"{result['recall']:.0%} caught, {result['false_alarms']:,} false alarms")
    print("Saved. live.py will use the team from now on.")
    return result


if __name__ == "__main__":
    main()
