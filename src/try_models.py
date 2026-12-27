"""Try several kinds of model on the same data and pick the best one by its validation score.

Usage: python src/try_models.py data/HI-Small_Trans.csv          (needs: pip install lightgbm catboost)
Run train_baseline.py and train_gnn.py first: their saved models are scored, not trained again.
Results go to reports/try_models.json. No existing model, alert or report is changed.

Every model learns from the oldest 60% and is compared on the next 20%. The newest 20% is only
used to report how each one does, never to choose. Finished models are kept in
reports/try_models/, so a stopped run carries on where it left off.
"""
import argparse
import json
import time
from pathlib import Path

import numpy as np
import torch
from sklearn.metrics import average_precision_score

from data import drop_thin_tail, load, time_split
from features import build
from train_baseline import best_f1_threshold, evaluate

ROOT = Path(__file__).resolve().parent.parent
CATS = ["payment_format", "payment_currency"]
SEED = 42


def logistic(X, y, train, val):
    from sklearn.compose import ColumnTransformer
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler
    nums = [c for c in X.columns if c not in CATS]
    model = make_pipeline(
        ColumnTransformer([("n", make_pipeline(SimpleImputer(strategy="constant", fill_value=0), StandardScaler()), nums),
                           ("c", OneHotEncoder(handle_unknown="ignore"), CATS)]),
        LogisticRegression(max_iter=300))
    model.fit(X[train], y[train])
    return lambda rows: model.predict_proba(X[rows])[:, 1]


def forest(X, y, train, val):
    from sklearn.ensemble import RandomForestClassifier
    Z = X.copy()
    for c in CATS:
        Z[c] = Z[c].cat.codes
    Z = Z.fillna(0).to_numpy("float32")
    model = RandomForestClassifier(200, min_samples_leaf=5, max_features=0.5, max_samples=0.3, n_jobs=-1, random_state=SEED)
    model.fit(Z[train], y[train])
    return lambda rows: model.predict_proba(Z[rows])[:, 1]


def fit_lightgbm(X, y, train, val, weight=1):
    import lightgbm as lgb
    model = lgb.LGBMClassifier(n_estimators=1500, learning_rate=0.03, num_leaves=63, min_child_samples=100, subsample=0.8,
                               subsample_freq=1, colsample_bytree=0.8, reg_lambda=5, scale_pos_weight=weight,
                               random_state=SEED, verbose=-1)
    model.fit(X[train], y[train], eval_set=[(X[val], y[val])], eval_metric="average_precision",
              callbacks=[lgb.early_stopping(80, first_metric_only=True, verbose=False)])
    return model


def lightgbm(X, y, train, val, weight=1):
    model = fit_lightgbm(X, y, train, val, weight)
    return lambda rows: model.predict_proba(X[rows])[:, 1]


def catboost(X, y, train, val, weight=1):
    from catboost import CatBoostClassifier, Pool
    Z = X.copy()
    for c in CATS:
        Z[c] = Z[c].cat.codes.astype("int32")  # numbers, not text, to save memory
    model = CatBoostClassifier(iterations=1200, learning_rate=0.08, depth=7, eval_metric="PRAUC", scale_pos_weight=weight,
                               early_stopping_rounds=80, metric_period=5, random_seed=SEED,
                               boosting_type="Plain", max_ctr_complexity=1, verbose=False,
                               allow_writing_files=False)
    model.fit(Pool(Z[train], y[train], CATS), eval_set=Pool(Z[val], y[val], CATS))
    return lambda rows: model.predict_proba(Pool(Z[rows], cat_features=CATS))[:, 1]


# Each model that is new here gets a normal try and, where it matters, one with extra weight on laundering.
NEW = {
    "Logistic regression": logistic,
    "Random forest": forest,
    "LightGBM": lightgbm,
    "LightGBM, laundering x10": lambda *a: lightgbm(*a, weight=10),
    "CatBoost": catboost,
    "CatBoost, laundering x10": lambda *a: catboost(*a, weight=10),
}


def saved_xgboost(X, reports):
    import xgboost as xgb
    model = xgb.XGBClassifier(enable_categorical=True)
    model.load_model(reports / "baseline_model.json")
    return lambda rows: model.predict_proba(X[rows])[:, 1]


def saved_graph(df, X, train, reports, device):
    from gnn import NeighbourhoodGNN
    from graph import Preprocessor, TransactionGraph
    from train_gnn import predict
    s = json.loads((reports / "gnn.json").read_text())["settings"]
    X = X.drop(columns=s.get("drop", []))
    pre = Preprocessor().fit(X, train)
    num, cat = pre.transform(X)
    graph = TransactionGraph(df, num, cat, k=s["k"], window=60 * s.get("window_hours", 24), device=device)
    model = NeighbourhoodGNN(num.shape[1], pre.cat_sizes).to(device)
    model.load_state_dict(torch.load(reports / "gnn_model.pt", map_location=device))
    return lambda rows: predict(model, graph, rows, 4096)


def logit(p):
    p = np.clip(np.asarray(p, "float64"), 1e-7, 1 - 1e-7)
    return np.log(p / (1 - p))


def mix(a, b, w):
    """Two models' opinions together: w of the first, the rest of the second."""
    return 1 / (1 + np.exp(-(w * logit(a) + (1 - w) * logit(b))))


def gap_range(y, a, b, rounds=200):
    """How much a beats b by, over many reshuffled versions of the test period (95% range)."""
    rng, gaps = np.random.default_rng(0), []
    for _ in range(rounds):
        w = rng.poisson(1, len(y)).astype("float64")
        gaps.append(average_precision_score(y, a, sample_weight=w) - average_precision_score(y, b, sample_weight=w))
    return [float(x) for x in np.percentile(gaps, [2.5, 97.5])]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--reports", default=str(ROOT / "reports"))
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = ap.parse_args(argv)
    reports = Path(args.reports)
    keep = reports / "try_models"
    keep.mkdir(parents=True, exist_ok=True)

    print("Loading", args.csv, flush=True)
    df, _ = drop_thin_tail(load(args.csv))
    for f in ("baseline", "gnn"):
        if json.loads((reports / f"{f}.json").read_text())["data"]["rows"] != len(df):
            raise SystemExit(f"reports/{f}.json is from other data. Train it on this file first.")
    y = df["is_laundering"].to_numpy()
    train, val, test = time_split(df)
    X = build(df)

    jobs = {"XGBoost (yours)": lambda: saved_xgboost(X, reports),
            "Graph model (yours)": lambda: saved_graph(df, X, train, reports, args.device),
            **{name: (lambda f=f: f(X, y, train, val)) for name, f in NEW.items()}}
    scores = {}
    for name, job in jobs.items():
        file = keep / ("".join(c if c.isalnum() else "_" for c in name) + f"_{len(df)}.npz")
        if not file.exists():
            start = time.time()
            score = job()
            np.savez(file, val=score(val), test=score(test))
            print(f"{name}: done in {time.time() - start:.0f}s", flush=True)
        with np.load(file) as z:
            scores[name] = (z["val"], z["test"])

    ap_val = lambda name: average_precision_score(y[val], scores[name][0])
    graph = "Graph model (yours)"
    table = max((n for n in scores if n != graph), key=ap_val)
    weight = max((0.25, 0.5, 0.75), key=lambda w: average_precision_score(y[val], mix(scores[graph][0], scores[table][0], w)))
    team = f"Graph model + {table.replace(' (yours)', '')}"
    scores[team] = tuple(mix(g, t, weight) for g, t in zip(scores[graph], scores[table]))

    rows = []
    for name, (v, t) in scores.items():
        cut = best_f1_threshold(y[val], v)
        rows.append({"model": name, "validation": float(ap_val(name)), "threshold": cut, **evaluate(y[test], t, cut)})
    rows.sort(key=lambda r: -r["validation"])
    best = rows[0]["model"]
    result = {"rows": len(df), "graph_weight_in_team": weight, "best_by_validation": best, "models": rows}
    if best != graph:
        result["test_gap_over_graph_model_95"] = gap_range(y[test], scores[best][1], scores[graph][1])
    (reports / "try_models.json").write_text(json.dumps(result, indent=2))

    print(f"\n{'model':36s}{'validation':>11s}{'test':>8s}{'right':>7s}{'caught':>8s}{'false alarms':>14s}")
    for r in rows:
        print(f"{r['model']:36s}{r['validation']:>11.3f}{r['pr_auc']:>8.3f}{r['precision']:>7.0%}{r['recall']:>8.0%}"
              f"{r['false_alarms']:>14,}")
    print(f"\nBest by validation: {best}")
    if best != graph:
        lo, hi = result["test_gap_over_graph_model_95"]
        print(f"On the test period it differs from your graph model by {lo:+.3f} to {hi:+.3f} (95% range). "
              + ("So the gain isn't just down to which payments were in the test, "
                 "but train the graph model again with another --seed before relying on it." if lo > 0 else "That could be luck, so there is no clear reason to switch."))
    return result


if __name__ == "__main__":
    main()
