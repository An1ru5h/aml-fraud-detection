import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from data import load
from features import build
from gnn import NeighbourhoodGNN
from graph import SETS, Preprocessor, TransactionGraph, minutes
from make_sample import make
import train_gnn


@pytest.fixture(scope="module")
def csv(tmp_path_factory):
    path = tmp_path_factory.mktemp("g") / "s.csv"
    make(path, n=4000, chains=30)
    return path


@pytest.fixture(scope="module")
def df(csv):
    return load(csv)


def scores(df, pre, model):
    num, cat = pre.transform(build(df))
    graph = TransactionGraph(df, num, cat, k=4)
    model.eval()
    with torch.no_grad():
        return model(*graph.inputs(torch.arange(len(df)))).numpy()


@pytest.mark.parametrize("window", [1440, 3 * 1440])
def test_neighbours_match_slow_version(window):
    # Few accounts and a short span, so every row has many neighbours.
    rng = np.random.default_rng(0)
    n = 600
    df = pd.DataFrame({
        "timestamp": pd.Timestamp("2022-09-01") + pd.to_timedelta(np.sort(rng.integers(5000, size=n)), "min"),
        "sender": rng.choice(list("abcde"), n), "receiver": rng.choice(list("abcde"), n),
    })
    k = 3
    graph = TransactionGraph(df, np.zeros((n, 1), "float32"), np.zeros((n, 1), "int64"), k=k, window=window)
    got = graph.gather(torch.arange(n))
    t, s, r = minutes(df), df["sender"].to_numpy(), df["receiver"].to_numpy()
    for name, g in zip(SETS, got):
        centre = s if name.startswith("sender") else r
        hist = s if name.endswith("out") else r
        far = r if name.endswith("out") else s
        other = r if name.startswith("sender") else s
        for i in range(n):
            m = np.flatnonzero((hist == centre[i]) & (t >= t[i] - window) & (t < t[i]))
            newest = m[::-1][:k]  # rows are in time order
            valid = g["valid"][i].numpy()
            assert g["count"][i] == len(m)
            assert valid.sum() == len(newest)
            assert (g["nb"][i].numpy()[valid] == newest).all()
            assert (g["pair"][i].numpy()[valid] == (far[newest] == other[i])).all()
            assert (g["gap"][i].numpy()[valid] > 0).all()


def test_scores_do_not_see_the_future(df):
    cut = df["timestamp"].iloc[len(df) // 2]
    past = df[df["timestamp"] <= cut]
    pre = Preprocessor().fit(build(past), slice(None))
    torch.manual_seed(0)
    model = NeighbourhoodGNN(len(pre.mean), pre.cat_sizes, d=16)
    np.testing.assert_allclose(scores(df, pre, model)[: len(past)], scores(past, pre, model),
                               rtol=1e-5, atol=1e-6)


def test_label_is_not_an_input(df):
    pre = Preprocessor().fit(build(df), slice(None))
    torch.manual_seed(0)
    model = NeighbourhoodGNN(len(pre.mean), pre.cat_sizes, d=16)
    flipped = df.assign(is_laundering=1 - df["is_laundering"])
    np.testing.assert_array_equal(scores(df, pre, model), scores(flipped, pre, model))


def test_training_runs_end_to_end(csv, tmp_path):
    results = train_gnn.main([str(csv), "--out", str(tmp_path), "--epochs", "1",
                              "--batch", "512", "--k", "4", "--device", "cpu", "--window-hours", "72"])
    saved = json.loads((tmp_path / "gnn.json").read_text())
    assert 0 <= saved["gnn"]["pr_auc"] <= 1 and saved["settings"]["window_hours"] == 72
    assert saved["gnn"] == json.loads(json.dumps(results["gnn"]))
    assert (tmp_path / "gnn_model.pt").exists()
