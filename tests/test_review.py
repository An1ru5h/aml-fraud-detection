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
    assert "Tick both checks" in at.error[0].value  # nothing saved, and the reason is still there
    assert json.loads((cases / f"{first}.json").read_text())["status"] == "pending_review"
    assert next(t for t in at.text_area if t.label.startswith("Reason")).value == "Money forwarded within an hour"
    [c.check() for c in at.checkbox]
    next(b for b in at.button if b.label == "Approve").click().run()
    assert not at.exception
    case = json.loads((cases / f"{first}.json").read_text())
    assert case["status"] == "approved" and case["history"][0]["reviewer"] == "Ana"
    assert len(case["history"][0]["checks"]) == 2
    assert at.session_state["selected"] != first  # on to the next pending case


def pack(i, score, a, b, time):
    return {"alert_id": f"T{i}", "model": {"score": score, "rank": i, "out_of": 9, "threshold": 0.5},
            "transaction": {"id": f"T{i}", "time": f"2022-09-01 {time}", "from": a, "to": b,
                            "paid": "1,000.00 US Dollar", "format": "ACH", "model_score": score},
            "features": {"hour": 8}, "before": {}, "during": {}, "after": {}}


@pytest.fixture
def ring(tmp_path, monkeypatch):
    """T1, T2, T3 share account HUB; T1 and T2 have reports; T9 is a separate case."""
    packs = [pack(1, 0.99, "A", "HUB", "08:00"), pack(2, 0.98, "B", "HUB", "09:00"),
             pack(3, 0.97, "HUB", "C", "10:00"), pack(9, 0.60, "X", "Y", "08:00")]
    (tmp_path / "alerts.json").write_text(json.dumps(packs))
    cases = tmp_path / "cases"
    cases.mkdir()
    for i, cites in (("T1", ["T1", "T3"]), ("T2", ["T2"]), ("T9", ["T9"])):
        report = {"summary": "s", "risk_level": "high", "recommendation": "escalate", "typologies": [],
                  "narrative": "n", "evidence": [{"finding": "f", "transaction_ids": cites}],
                  "mitigating_factors": [], "next_steps": []}
        (cases / f"{i}.json").write_text(json.dumps({"alert_id": i, "status": "pending_review", "report": report}))
    monkeypatch.setenv("REVIEW_CASES", str(cases))
    monkeypatch.setenv("REVIEW_ALERTS", str(tmp_path / "alerts.json"))
    return cases


def test_linked_alerts_become_one_case(ring):
    evidence = review_store.load_evidence(ring.parent / "alerts.json")
    groups = review_store.group_cases(review_store.load_cases(ring, evidence), evidence)
    assert [(g["alerts"], [c["alert_id"] for c in g["reports"]]) for g in groups] == [
        (["T1", "T2", "T3"], ["T1", "T2"]), (["T9"], ["T9"])]


def test_group_decision_is_kept_for_every_alert(ring):
    with pytest.raises(ValueError):
        review_store.decide_group(ring, "T1", ["T3"], "approved", "", "why")
    assert not (ring / review_store.LOG).exists()  # nothing half-saved
    review_store.decide_group(ring, "T1", ["T2", "T3", "T1"], "approved", "Ana", "one ring")
    log = [json.loads(x) for x in (ring / review_store.LOG).read_text().splitlines()]
    assert [(e["alert_id"], e.get("decided_with")) for e in log] == [("T1", None), ("T2", "T1"), ("T3", "T1")]
    assert log[0]["also_covers"] == ["T2", "T3"]
    evidence = review_store.load_evidence(ring.parent / "alerts.json")
    status = review_store.alert_status(ring, review_store.load_cases(ring, evidence))
    assert status == {"T1": "approved", "T2": "approved", "T3": "approved", "T9": "pending_review"}


def test_screen_reviews_a_ring(ring):
    at = AppTest.from_file(str(ROOT / "app" / "review.py"), default_timeout=60).run()
    assert not at.exception
    assert at.session_state["selected"] == "T1" and at.sidebar.metric[0].value == "2"  # two cases, not three
    covers = next(m for m in at.multiselect if m.label.startswith("Other linked"))
    assert covers.options == ["T2", "T3"] and covers.value == ["T3"]  # only the one the report cites
    at.text_input(key="reviewer").set_value("Ana")
    next(t for t in at.text_area if t.label.startswith("Reason")).set_value("fan-in")
    [c.check() for c in at.checkbox]
    next(b for b in at.button if b.label == "Approve").click().run()
    assert not at.exception
    assert at.session_state["selected"] == "T2"  # the other report in the same case comes next
    next(t for t in at.text_area if t.label.startswith("Reason")).set_value("ordinary")
    next(b for b in at.button if b.label == "Reject").click().run()
    assert not at.exception and at.session_state["selected"] == "T9"
    log = [json.loads(x) for x in (ring / review_store.LOG).read_text().splitlines()]
    assert [(e["alert_id"], e["decision"]) for e in log] == [("T1", "approved"), ("T3", "approved"), ("T2", "rejected")]
