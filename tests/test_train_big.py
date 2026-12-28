import json
import sys
from pathlib import Path

import numpy as np
import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import train_big as tb
from data import drop_thin_tail, load, time_split
from features import build
from gnn import NeighbourhoodGNN
from graph import Preprocessor, TransactionGraph
from make_sample import make


def test_lean_reading_gives_the_same_model_inputs(tmp_path):
    make(tmp_path / "s.csv", 6000)
    a, b = load(tmp_path / "s.csv"), tb.load_lean(tmp_path / "s.csv", chunk=700)[0]
    assert (a["is_laundering"] == b["is_laundering"]).all() and (a["timestamp"] == b["timestamp"]).all()
    Xa, Xb, first = build(a), build(b), np.arange(len(a)) < 3000
    pa, pb = Preprocessor().fit(Xa, first), Preprocessor().fit(Xb, first)
    assert pa.vocab == pb.vocab
    (na, ca), (nb, cb) = pa.transform(Xa), tb.transform_lean(pb, Xb, chunk=900)
    np.testing.assert_allclose(na, nb, atol=1e-5)
    np.testing.assert_array_equal(ca, cb)
    model = NeighbourhoodGNN(na.shape[1], pa.cat_sizes).eval()
    idx = torch.arange(2000, 2400)
    with torch.no_grad():
        np.testing.assert_allclose(model(*TransactionGraph(a, na, ca).inputs(idx)), model(*TransactionGraph(b, nb, cb).inputs(idx)), atol=1e-4)


def test_shared_payments_are_found(tmp_path):
    make(tmp_path / "s.csv", 3000)
    lines = (tmp_path / "s.csv").read_text().splitlines(keepends=True)
    (tmp_path / "part.csv").write_text("".join(lines[:1] + lines[500:900]))
    whole, part = tb.load_lean(tmp_path / "s.csv", 700)[1], tb.load_lean(tmp_path / "part.csv")[1]
    assert np.isin(part, whole).all() and 400 <= np.isin(whole, part).sum() < 420


def test_run_saves_a_model_the_live_engine_can_use(tmp_path, capsys):
    make(tmp_path / "small.csv", 6000)
    make(tmp_path / "big.csv", 9000)
    r = tb.main([str(tmp_path / "big.csv"), str(tmp_path / "small.csv"), "--out", str(tmp_path), "--hours", "0.02", "--round", "3000",
                 "--patience", "1", "--device", "cpu"])
    assert r["best_step"] in ("bigger file", "small file") and "this new one" in capsys.readouterr().out
    import live
    setup = json.loads((tmp_path / "gnn_big_live.json").read_text())
    scorer = live.load_scorer(setup, tmp_path / "gnn_big_model.pt")
    df, _ = drop_thin_tail(load(tmp_path / "small.csv"))
    _, _, test = time_split(df)
    pay = [{"id": "x", "t": live.to_minute(d.timestamp.strftime("%Y-%m-%d %H:%M")), "sender": d.sender, "receiver": d.receiver, "paid": d.amount_paid,
            "paid_currency": d.payment_currency, "received": d.amount_received, "received_currency": d.receiving_currency, "format": d.payment_format}
           for d in df.itertuples()]
    np.testing.assert_allclose(scorer.add(pay)[test], np.load(tmp_path / "gnn_big_scores.npz")["test"], atol=1e-4)
