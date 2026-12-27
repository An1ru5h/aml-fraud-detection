import json
import sys
from contextlib import closing
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
import ledger
import live_ai as ai
from alerts import Evidence
from data import drop_thin_tail, load
from features import build
from make_sample import make
from test_agent import error, reply, report


@pytest.fixture(scope="module")
def books(tmp_path_factory):
    d = tmp_path_factory.mktemp("ai")
    make(d / "s.csv", 6000)
    ledger.build(d / "s.csv", d / "ledger.db")
    df, _ = drop_thin_tail(load(d / "s.csv"))
    return d / "ledger.db", df


def alert(db, i, score=0.9):
    return {**ledger.Ledger(db).transaction(f"T{i}"), "model_score": score}


def test_nothing_after_now_can_be_seen(books):
    db, df = books
    busy = df["sender"].value_counts().index[0]
    now = df["timestamp"].iloc[len(df) // 2].strftime("%Y-%m-%d %H:%M")
    full, then = ledger.Ledger(db), ai.LedgerAt(db, now)
    seen = then.activity(busy, limit=100)
    assert 0 < seen["total"] < full.activity(busy)["total"] and all(t["time"] <= now for t in seen["shown"])
    s = then.summary(busy)
    assert s["paid_out"]["last"] <= now
    late = df.index[df["timestamp"] > pd.Timestamp(now)][0]
    with pytest.raises(ValueError, match="no transaction"):
        then.transaction(f"T{late}")
    early = df.index[(df["sender"] == busy) & (df["timestamp"] <= pd.Timestamp(now))][-1]
    assert all(x["time"] <= now for x in then.trace(f"T{early}", "backward", 168)["links"] + then.trace(f"T{early}", "forward", 168)["links"])


def test_evidence_matches_the_batch_packs(books):
    db, df = books
    ev = Evidence(df, build(df), np.zeros(len(df)))
    for i in np.random.default_rng(1).choice(np.arange(1500, 4500), 40, replace=False):
        a = alert(db, i)
        now = (pd.Timestamp(a["time"]) + pd.Timedelta(hours=30)).strftime("%Y-%m-%d %H:%M")
        got = ai.build_pack(ai.LedgerAt(db, now), a, [a], 100, 0.5)
        want = ev.pack(i, 1, 100, 0.5)
        for when in ("before", "during", "after"):
            for name, g in want[when].items():
                assert got[when][name]["total"] == g["total"]
                assert [t["id"] for t in got[when][name]["shown"]] == [t["id"] for t in g["shown"]]
        for k, v in want["features"].items():
            assert got["features"][k] == (pytest.approx(v, rel=1e-3, abs=0.02) if isinstance(v, float) else v), k


def job(folder, db, i=2000):
    a = alert(db, i)
    ai.write(folder, "j", {"state": "queued", "as_of": a["time"], "scored": 50, "threshold": 0.5, "alert": a["id"], "alerts": [a], "progress": None, "message": ""})
    return a


def play(replies, sent=None):
    replies = iter(replies)

    def post(url, body, headers):
        if sent is not None:
            sent.append(json.dumps(body))
        r = next(replies)
        if isinstance(r, Exception):
            raise r
        return r
    return post


def test_it_investigates_with_the_past_only(books, tmp_path):
    db, df = books
    a, sent = job(tmp_path, db), []
    ai.work(tmp_path, db, "j", play([reply(calls=[("account_summary", json.dumps({"account": a["from"]}))]), reply("ok"),
                                     reply(report(ids=(a["id"],), summary=f"Paid {a['paid']}."))], sent))
    done = ai.read(tmp_path, "j")
    assert done["state"] == "done" and done["result"]["report"]["recommendation"] == "escalate"
    assert not any(done["result"]["self_check"]["final"].values())
    assert "whole period, about 10 days" not in done["result"]["lookups"][0]["result"].lower() and a["time"] in done["result"]["lookups"][0]["result"]
    later = {f"T{i}" for i in df.index[df["timestamp"] > pd.Timestamp(a["time"])]}
    assert not later & set(ledger.TX_ID.findall(" ".join(sent)))
    assert "launder" not in json.dumps(ai.build_pack(ai.LedgerAt(db, a["time"]), a, [a], 50, 0.5)).lower()


def test_free_limit_saves_progress_and_carries_on(books, tmp_path):
    db, _ = books
    a = job(tmp_path, db)
    look = reply(calls=[("related_alerts", "{}")])
    ai.work(tmp_path, db, "j", play([look, error(429, Retry_After="3000")]))
    paused = ai.read(tmp_path, "j")
    assert paused["state"] == "waiting" and len(paused["progress"]["lookups"]) == 1
    ai.work(tmp_path, db, "j", play([reply("ok"), reply(report(ids=(a["id"],), summary=f"Paid {a['paid']}."))]))
    assert len(ai.read(tmp_path, "j")["result"]["lookups"]) == 1


def test_errors_reach_the_screen_in_plain_words(books, tmp_path):
    db, _ = books
    job(tmp_path, db)
    ai.work(tmp_path, db, "j", play([error(401)]))
    assert "API key" in ai.read(tmp_path, "j")["message"]
    job(tmp_path, db)
    ai.work(tmp_path, db, "j", play([reply("ok"), reply("not a report")]))
    assert ai.read(tmp_path, "j")["state"] == "failed"
