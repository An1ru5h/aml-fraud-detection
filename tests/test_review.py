import json
import sys
from pathlib import Path

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from alerts import Evidence
from data import load
from features import build
from make_sample import make
import review_store


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Three drafted cases and their evidence, as the investigator would leave them."""
    make(tmp_path / "s.csv", n=4000, chains=30)
    df = load(tmp_path / "s.csv")
    ev = Evidence(df, build(df), np.random.default_rng(0).random(len(df)))
    rows = np.flatnonzero(df["is_laundering"].to_numpy() == 1)[:3]
    packs = [ev.pack(i, r + 1, len(df), 0.5) for r, i in enumerate(rows)]
    (tmp_path / "alerts.json").write_text(json.dumps(packs))
    cases = tmp_path / "cases"
    cases.mkdir()
    for p in packs:
        report = {"summary": "Money moved on fast.", "risk_level": "high", "recommendation": "escalate",
                  "typologies": ["fan-out"], "narrative": "Draft narrative.",
                  "evidence": [{"finding": "Forwarded within hours", "transaction_ids": [p["alert_id"]]}],
                  "mitigating_factors": [], "next_steps": ["Check the receiver"]}
        (cases / f"{p['alert_id']}.json").write_text(json.dumps(
            {"alert_id": p["alert_id"], "status": "pending_review", "report": report,
             "unknown_ids": [], "model": "test", "created": "2026-12-23T00:00:00+00:00"}))
    monkeypatch.setenv("REVIEW_CASES", str(cases))
    monkeypatch.setenv("REVIEW_ALERTS", str(tmp_path / "alerts.json"))
    return cases, [p["alert_id"] for p in packs]


def test_decision_needs_name_and_reason(workspace):
    cases, ids = workspace
    with pytest.raises(ValueError):
        review_store.decide(cases, ids[0], "approved", "", "looks right")
    with pytest.raises(ValueError):
        review_store.decide(cases, ids[0], "approved", "Ana", "  ")
    with pytest.raises(ValueError):
        review_store.decide(cases, ids[0], "maybe", "Ana", "why")
    assert json.loads((cases / f"{ids[0]}.json").read_text())["status"] == "pending_review"


def test_every_decision_is_kept(workspace):
    cases, ids = workspace
    review_store.decide(cases, ids[0], "approved", "Ana", "clear pass-through", "Edited narrative.")
    case = review_store.decide(cases, ids[0], "rejected", "Ben", "known payroll account")
    assert case["status"] == "rejected"
    assert [h["decision"] for h in case["history"]] == ["approved", "rejected"]
    assert case["history"][0]["edited_narrative"] == "Edited narrative."
    assert case["history"][1]["previous_status"] == "approved"
    assert case["report"]["narrative"] == "Draft narrative."  # the AI's draft is never overwritten
    log = [json.loads(line) for line in (cases / review_store.LOG).read_text().splitlines()]
    assert [(e["alert_id"], e["reviewer"]) for e in log] == [(ids[0], "Ana"), (ids[0], "Ben")]


def test_screen_refuses_decision_without_name_or_reason(workspace):
    cases, ids = workspace
    at = AppTest.from_file(str(ROOT / "app" / "review.py"), default_timeout=60).run()
    assert not at.exception
    next(b for b in at.button if b.label == "Approve").click().run()
    assert at.error, "expected an error message"
    assert all(json.loads(f.read_text())["status"] == "pending_review" for f in cases.glob("T*.json"))


def test_screen_records_approval_and_moves_on(workspace):
    cases, ids = workspace
    at = AppTest.from_file(str(ROOT / "app" / "review.py"), default_timeout=60).run()
    first = at.session_state["selected"]
    at.text_input(key="reviewer").set_value("Ana")
    next(t for t in at.text_area if t.label.startswith("Reason")).set_value("Money forwarded within an hour")
    next(b for b in at.button if b.label == "Approve").click().run()
    assert not at.exception
    case = json.loads((cases / f"{first}.json").read_text())
    assert case["status"] == "approved" and case["history"][0]["reviewer"] == "Ana"
    assert at.session_state["selected"] != first  # on to the next pending case
