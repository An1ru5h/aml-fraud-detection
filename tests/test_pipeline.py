import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from data import drop_thin_tail, load, time_split
from features import _past_window, build
from make_sample import make


@pytest.fixture(scope="module")
def df(tmp_path_factory):
    path = tmp_path_factory.mktemp("d") / "s.csv"
    make(path, n=4000, chains=30)
    return load(path)


def test_thin_tail_is_dropped(df):
    kept, dropped = drop_thin_tail(df)
    assert dropped == 40
    assert kept["timestamp"].max() < pd.Timestamp("2022-09-11")


def test_split_is_in_time_order(df):
    train, val, test = time_split(df)
    ts = df["timestamp"]
    assert ts[train].max() < ts[val].min() and ts[val].max() < ts[test].min()
    assert (train.astype(int) + val + test == 1).all()


def test_window_matches_slow_version():
    rng = np.random.default_rng(1)
    k, q = rng.integers(5, size=300), rng.integers(5, size=300)
    t, a = rng.integers(5000, size=300), rng.random(300)
    n, s = _past_window(k, t, a, q, t)
    for i in range(300):
        m = (k == q[i]) & (t >= t[i] - 1440) & (t < t[i])
        assert n[i] == m.sum()
        assert s[i] == pytest.approx(a[m].sum(), abs=1e-6)


def test_features_do_not_see_the_future(df):
    cut = df["timestamp"].iloc[len(df) // 2]
    past = df[df["timestamp"] <= cut]
    pd.testing.assert_frame_equal(build(df).loc[past.index], build(past))


def test_label_is_not_a_feature(df):
    flipped = df.assign(is_laundering=1 - df["is_laundering"])
    pd.testing.assert_frame_equal(build(df), build(flipped))
