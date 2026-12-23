"""Cases for human review: load them with their evidence, and record each decision.

A case file in reports/cases/ starts as "pending_review". A reviewer approves or rejects
it, always with their name and a reason. Every decision is kept: in the case's own history
and in an append-only log, so a later change never erases an earlier one.
"""
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

DECISIONS = ("approved", "rejected")
LOG = "_decisions.jsonl"


def load_evidence(alerts_path):
    path = Path(alerts_path)
    if not path.exists():
        return {}
    return {p["alert_id"]: p for p in json.loads(path.read_text())}


def load_cases(cases_dir, evidence):
    """All cases, highest model score first, each with its evidence pack attached."""
    cases = []
    for f in Path(cases_dir).glob("T*.json"):
        case = json.loads(f.read_text())
        case["evidence"] = evidence.get(case["alert_id"])
        cases.append(case)
    score = lambda c: (c["evidence"] or {}).get("model", {}).get("score", 0)
    return sorted(cases, key=score, reverse=True)


def _write_atomic(path, text):
    """Write the whole file or nothing, so a crash never leaves a half-written case."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def decide(cases_dir, alert_id, decision, reviewer, reason, narrative=None):
    """Record a reviewer's decision on a case and return the updated case."""
    if decision not in DECISIONS:
        raise ValueError(f"decision must be one of {DECISIONS}")
    if not reviewer.strip() or not reason.strip():
        raise ValueError("a decision needs the reviewer's name and a reason")
    cases_dir = Path(cases_dir)
    path = cases_dir / f"{alert_id}.json"
    case = json.loads(path.read_text())
    entry = {
        "decision": decision, "reviewer": reviewer.strip(), "reason": reason.strip(),
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ai_recommendation": case.get("report", {}).get("recommendation"),
        "previous_status": case.get("status"),
    }
    original = case.get("report", {}).get("narrative")
    if narrative is not None and narrative.strip() != (original or "").strip():
        entry["edited_narrative"] = narrative.strip()
    case["status"] = decision
    case.setdefault("history", []).append(entry)
    _write_atomic(path, json.dumps(case, indent=2))
    with open(cases_dir / LOG, "a", encoding="utf-8") as log:
        log.write(json.dumps({"alert_id": alert_id, **entry}) + "\n")
    return case


def summary(cases):
    counts = {"pending_review": 0, "approved": 0, "rejected": 0}
    for c in cases:
        counts[c.get("status", "pending_review")] = counts.get(c.get("status"), 0) + 1
    return counts
