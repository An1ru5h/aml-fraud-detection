import json
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
import torch
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import ledger
import live
import live_store as store
from data import drop_thin_tail, load
from features import build
from gnn import NeighbourhoodGNN
from graph import Preprocessor
from make_sample import make


@pytest.fixture
def ready(tmp_path):
    """A set-up live engine with an untrained model whose cut-off flags the top few payments."""
    make(tmp_path / "s.csv", 6000)
    ledger.build(tmp_path / "s.csv", tmp_path / "ledger.db")
    df, _ = drop_thin_tail(load(tmp_path / "s.csv"))
    pre = Preprocessor().fit(build(df), np.ones(len(df), bool))
    torch.manual_seed(0)
    model = NeighbourhoodGNN(len(pre.mean), pre.cat_sizes)
    torch.save(model.state_dict(), tmp_path / "gnn_model.pt")
    start = df["timestamp"].iloc[int(len(df) * 0.8)].strftime("%Y-%m-%d %H:%M")
    live.save_setup(tmp_path / "gnn_live.json", pre, {"k": 4}, 0.5, start)
    setup = json.loads((tmp_path / "gnn_live.json").read_text())
    new = lambda: live.load_scorer(setup, tmp_path / "gnn_model.pt")
    with closing(live.Feed(tmp_path / "ledger.db")) as feed:
        scorer = new()
        got = np.concatenate([scorer.add(b) for _, b in feed.minutes(live.to_minute(start) - 1440)])
    return tmp_path, new, live.to_minute(start), float(np.quantile(got, 0.97))


def run(ready, speed=0, hours=None):
    folder, new, start, cut = ready
    with closing(live.Feed(folder / "ledger.db")) as feed:
        return live.replay(new(), feed, start, cut, live.Output(folder / "live"), speed, hours, say=lambda *_: None, model="test model")


def test_trying_a_payment_changes_nothing(ready):
    folder, new, start, _ = ready
    with closing(live.Feed(folder / "ledger.db")) as feed:
        minutes = list(feed.minutes(start - 1440))
    plain, asked = new(), new()
    for _, batch in minutes[:400]:
        np.testing.assert_array_equal(plain.add(batch), asked.add(batch))
        assert 0 <= asked.peek({**batch[0], "paid": 9999.0}) <= 1


def test_screen_can_ask_and_stop_while_it_runs(ready):
    folder = ready[0] / "live"
    t = threading.Thread(target=run, args=(ready, 60))
    t.start()
    while store.status(folder)["state"] != "running" and t.is_alive():
        time.sleep(0.05)
    p = {"sender": "1_A", "receiver": "2_B", "paid": 9500.0, "paid_currency": "US Dollar", "received": 9500.0,
         "received_currency": "US Dollar", "format": "ACH"}
    got = store.try_payment(folder, p)
    assert 0 <= got["score"] <= 1 and got["alert"] == (got["score"] >= got["threshold"])
    with pytest.raises(ValueError, match="bank_account"):
        store.try_payment(folder, {**p, "sender": "nobody"})
    with pytest.raises(ValueError, match="already running"):
        store.start(folder, 60)
    store.stop(folder)
    t.join(20)
    assert not t.is_alive() and store.status(folder)["state"] == "stopped"


def test_silent_replay_is_reported(tmp_path):
    (tmp_path / "status.json").write_text(json.dumps({"state": "running", "run": "x", "updated": time.time() - 500}))
    assert store.status(tmp_path)["state"] == "lost"
    (tmp_path / "status.json").write_text(json.dumps({"state": "finished"}))  # written by the first version of live.py
    assert store.status(tmp_path)["state"] == "none"


def test_new_alerts_after_a_decision_are_pointed_out(tmp_path):
    alert = lambda i, t, to: {"id": i, "time": f"2022-09-08 {t}", "from": "1_A", "to": to, "paid": "5.00 Euro", "format": "ACH", "model_score": 0.9}
    lines = [alert("T1", "10:00", "2_B"), alert("T2", "11:00", "3_C")]
    write = lambda: (tmp_path / "alerts.jsonl").write_text("".join(json.dumps(a) + "\n" for a in lines))
    write()
    case = store.cases(tmp_path, "r1")[0]
    with pytest.raises(ValueError, match="name and a reason"):
        store.decide(tmp_path, "r1", case, "Close", "", "x")
    store.decide(tmp_path, "r1", case, "Escalate", "Ani", "Fast spread")
    lines.append(alert("T3", "12:00", "4_D"))
    write()
    case = store.cases(tmp_path, "r1")[0]
    assert case["decision"]["decision"] == "Escalate" and case["new"] == ["T3"]
    assert store.cases(tmp_path, "r2")[0]["decision"] is None  # another replay starts fresh
    assert "sent flagged payments to 3 accounts" in " ".join(store.facts(case["alerts"]))


def test_page_shows_cases_and_saves_a_decision(ready, monkeypatch):
    folder = ready[0]
    monkeypatch.setenv("REVIEW_REPORTS", str(folder))
    monkeypatch.setenv("REVIEW_LEDGER", str(folder / "ledger.db"))
    page = AppTest.from_file(str(ROOT / "app" / "pages" / "Live.py"), default_timeout=60)
    page.run()
    assert not page.exception and "Press Start" in page.info[0].value
    alerts = run(ready)
    page.run()
    assert not page.exception
    assert {m.label: m.value for m in page.metric}["Alerts"] == f"{len(alerts):,}"
    save = lambda: next(b for b in page.button if b.label == "Save decision").click().run()
    save()
    assert "Choose a decision" in page.error[0].value
    page.radio[0].set_value("Close")
    page.text_input(key="live_reviewer").set_value("Ani")
    page.text_area[0].set_value("Ordinary payment")
    save()
    assert not page.exception and any("**Close** by Ani" in m.value for m in page.markdown)
