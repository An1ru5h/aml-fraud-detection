import json
import sys
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import ledger
import live
from data import drop_thin_tail, load
from features import build
from gnn import NeighbourhoodGNN
from graph import Preprocessor, TransactionGraph
from make_sample import make


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    """A busy sample: 60 accounts, so every payment has history and minutes are shared."""
    d = tmp_path_factory.mktemp("live")
    rng = np.random.default_rng(3)
    lines, money = [], ["US Dollar", "Euro"]
    for m in np.sort(rng.integers(6 * 1440, size=5000)):
        a, b = rng.integers(60, size=2)
        c, e = rng.choice(money, 2)
        amount = [100.0, 2500.0, round(float(rng.lognormal(6, 2)), 2)][rng.integers(3)]
        lines.append(f"2022/09/{1 + m // 1440:02d} {m % 1440 // 60:02d}:{m % 60:02d},{a % 7},A{a},{b % 7},A{b},"
                     f"{amount if c == e else round(amount * 0.9, 2)},{e},{amount},{c},{rng.choice(['ACH', 'Cheque'])},0\n")
    (d / "s.csv").write_text("Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,Amount Paid,"
                             "Payment Currency,Payment Format,Is Laundering\n" + "".join(lines))
    ledger.build(d / "s.csv", d / "ledger.db")
    return d


def offline(folder, window):
    """Scores from the training code, which sees the whole file at once."""
    df, _ = drop_thin_tail(load(folder / "s.csv"))
    X = build(df)
    pre = Preprocessor().fit(X, np.arange(len(df)) < 3000)
    torch.manual_seed(1)
    model = NeighbourhoodGNN(len(pre.mean), pre.cat_sizes, d=64).eval()
    graph = TransactionGraph(df, *pre.transform(X), k=5, window=window)
    with torch.no_grad():
        return pre, model, torch.sigmoid(model(*graph.inputs(torch.arange(len(df))))).numpy()


@pytest.mark.parametrize("window", [1440, 3 * 1440])
def test_live_scores_equal_offline_scores(data, window):
    pre, model, expected = offline(data, window)
    with closing(live.Feed(data / "ledger.db")) as feed:
        payments = [p for _, batch in feed.minutes(0) for p in batch]
    scorer, got, i, rng = live.LiveScorer(model, pre, k=5, window=window), [], 0, np.random.default_rng(0)
    while i < len(payments):  # arrive in uneven lumps that split minutes
        n = int(rng.integers(1, 9))
        got.append(scorer.add(payments[i:i + n]))
        i += n
    np.testing.assert_allclose(np.concatenate(got), expected, atol=1e-5)
    assert scorer.size < len(payments)  # old history is forgotten


def test_starting_later_gives_the_same_scores(data):
    pre, model, expected = offline(data, 1440)
    start = live.to_minute("2022-09-04 00:00")
    with closing(live.Feed(data / "ledger.db")) as feed:
        scorer = live.LiveScorer(model, pre, k=5)
        for _, batch in feed.minutes(start - 2 * 1440, start):
            assert scorer.add(batch, score=False) is None
        for _, batch in feed.minutes(start):
            np.testing.assert_allclose(scorer.add(batch), expected[[int(p["id"][1:]) for p in batch]], atol=1e-5)


def test_late_payment_is_refused(data):
    pre, model, _ = offline(data, 1440)
    p = {"id": "x", "t": 100, "sender": "1_A", "receiver": "2_B", "paid": 5.0, "paid_currency": "Euro", "received": 5.0,
         "received_currency": "Euro", "format": "Never seen before"}
    scorer = live.LiveScorer(model, pre)
    assert scorer.add([p]).shape == (1,) and len(scorer.add([])) == 0
    with pytest.raises(ValueError, match="time order"):
        scorer.add([{**p, "t": 99}])


def test_replay_writes_what_the_screen_reads(data, tmp_path):
    pre, model, expected = offline(data, 1440)
    cut = float(np.quantile(expected, 0.98))
    live.save_setup(tmp_path / "gnn_live.json", pre, {"k": 5}, cut, "2022-09-04 00:00")
    torch.save(model.state_dict(), tmp_path / "gnn_model.pt")
    args = ["replay", "--reports", str(tmp_path), "--ledger", str(data / "ledger.db"), "--speed", "0", "--device", "cpu"]
    live.main(args + ["--hours", "24"])
    status = json.loads((tmp_path / "live" / "status.json").read_text())
    alerts = [json.loads(x) for x in (tmp_path / "live" / "alerts.jsonl").read_text().splitlines()]
    assert status["state"] == "finished" and status["alerts"] == len(alerts) > 0
    assert all(a["time"].startswith("2022-09-04") for a in alerts) and status["recent"][0]["time"] == status["time"]
    # The feed shows a spread of the latest minute, not only the end of it.
    with closing(live.Feed(data / "ledger.db")) as feed:
        last = [p["id"] for t, batch in feed.minutes(live.to_minute(status["time"]), live.to_minute(status["time"]) + 1) for p in batch]
    shown = [r["id"] for r in status["recent"] if r["time"] == status["time"]]
    assert set(shown) <= set(last) and {last[0], last[-1]} <= set(shown)
    assert "label" not in json.dumps([status, alerts]).lower() and "launder" not in json.dumps([status, alerts]).lower()
    with pytest.raises(SystemExit, match="learned from"):
        live.main(args + ["--start", "2022-09-02 00:00"])
