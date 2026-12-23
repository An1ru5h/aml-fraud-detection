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

from groups import group_alerts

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


def _check(decision, reviewer, reason):
    if decision not in DECISIONS:
        raise ValueError(f"decision must be one of {DECISIONS}")
    if not reviewer.strip() or not reason.strip():
        raise ValueError("a decision needs the reviewer's name and a reason")


def _append(cases_dir, line):
    with open(Path(cases_dir) / LOG, "a", encoding="utf-8") as log:
        log.write(json.dumps(line) + "\n")


def decide(cases_dir, alert_id, decision, reviewer, reason, narrative=None, extra=None):
    """Record a reviewer's decision on a case and return the updated case."""
    _check(decision, reviewer, reason)
    cases_dir = Path(cases_dir)
    path = cases_dir / f"{alert_id}.json"
    case = json.loads(path.read_text())
    entry = {
        "decision": decision, "reviewer": reviewer.strip(), "reason": reason.strip(),
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ai_recommendation": case.get("report", {}).get("recommendation"),
        "previous_status": case.get("status"), **(extra or {}),
    }
    original = case.get("report", {}).get("narrative")
    if narrative is not None and narrative.strip() != (original or "").strip():
        entry["edited_narrative"] = narrative.strip()
    case["status"] = decision
    case.setdefault("history", []).append(entry)
    _write_atomic(path, json.dumps(case, indent=2))
    _append(cases_dir, {"alert_id": alert_id, **entry})
    return case


def decide_group(cases_dir, alert_id, also, decision, reviewer, reason, narrative=None, checks=None):
    """Record one decision for a report and the other alerts the reviewer says it covers.
    Each covered alert gets its own entry, pointing back to the report that was read."""
    _check(decision, reviewer, reason)
    also = [a for a in dict.fromkeys(also) if a != alert_id]
    extra = {**({"also_covers": also} if also else {}), **({"checks": list(checks)} if checks else {})}
    case = decide(cases_dir, alert_id, decision, reviewer, reason, narrative, extra)
    for a in also:
        link = {"decided_with": alert_id}
        if (Path(cases_dir) / f"{a}.json").exists():
            decide(cases_dir, a, decision, reviewer, reason, extra=link)
        else:  # an alert with no report of its own: the log is its only record
            _append(cases_dir, {"alert_id": a, "decision": decision, "reviewer": reviewer.strip(),
                                "reason": reason.strip(), "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                **link})
    return case


def alert_status(cases_dir, cases):
    """The latest decision for every alert that has one, with or without its own report."""
    status, path = {}, Path(cases_dir) / LOG
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entry = json.loads(line)
                status[entry["alert_id"]] = entry["decision"]
    status.update({c["alert_id"]: c.get("status", "pending_review") for c in cases})
    return status


def group_cases(cases, evidence):
    """Put reports whose alerts are linked into one case. Returns, highest score first,
    {key, alerts (all linked alerts, oldest first), reports (the drafted ones), status}."""
    linked = {a: g for g in group_alerts(list(evidence.values())) for a in g}
    by_key = {}
    for c in cases:  # already highest score first
        alerts = linked.get(c["alert_id"], [c["alert_id"]])
        by_key.setdefault(alerts[0], {"key": alerts[0], "alerts": alerts, "reports": []})["reports"].append(c)
    for g in by_key.values():
        found = {c.get("status", "pending_review") for c in g["reports"]}
        g["status"] = next(s for s in ("pending_review", "approved", "rejected") if s in found)
    return list(by_key.values())


def summary(cases):
    counts = {"pending_review": 0, "approved": 0, "rejected": 0}
    for c in cases:
        counts[c.get("status", "pending_review")] = counts.get(c.get("status"), 0) + 1
    return counts
