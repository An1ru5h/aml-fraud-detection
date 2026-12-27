"""What the live screen reads and writes: the replay's state, its cases, and people's decisions.

The replay (live.py) is a separate program. The two only share files in reports/live/.
"""
import json
import os
import subprocess
import sys
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from groups import group_alerts

DECISIONS = ("Escalate", "Need more information", "Close")
ACTIVE = ("starting", "loading", "running")
SILENT = {"starting": 120, "loading": 90, "running": 60}  # seconds without news before we say it has stopped


def _read(path, default):
    for _ in range(5):  # the replay may be swapping the file right now
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except (PermissionError, json.JSONDecodeError):
            time.sleep(0.05)
    return default


def _swap(tmp, target):
    for _ in range(20):  # Windows refuses the swap for a moment while someone is reading the file
        try:
            return os.replace(tmp, target)
        except PermissionError:
            time.sleep(0.05)
    os.replace(tmp, target)


def _lines(path):
    if not Path(path).exists():
        return []
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:  # the last line is still being written
            pass
    return out


def status(folder):
    s = _read(Path(folder) / "status.json", {"state": "none"})
    if s["state"] in ("running", "finished", "stopped") and "run" not in s:  # from before there was a live screen
        return {"state": "none"}
    if s["state"] in ACTIVE and time.time() - s.get("updated", 0) > SILENT[s["state"]]:
        s["state"] = "lost"
    return s


def start(folder, speed, extra=()):
    """Start the replay in the background."""
    folder = Path(folder)
    if status(folder)["state"] in ACTIVE:
        raise ValueError("a replay is already running")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "stop").unlink(missing_ok=True)
    (folder / "alerts.jsonl").write_text("")
    (folder / "status.json").write_text(json.dumps({"state": "starting", "updated": time.time()}))
    with open(folder / "log.txt", "w", encoding="utf-8") as log:
        return subprocess.Popen(
            [sys.executable, "-u", str(Path(__file__).with_name("live.py")), "replay", "--speed", str(speed), *extra],
            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def stop(folder):
    (Path(folder) / "stop").write_text("")


def try_payment(folder, payment, wait=8):
    """Ask the running replay to score a payment. It is not added to any account's history."""
    for side in ("sender", "receiver"):
        bank, _, account = payment[side].partition("_")
        if not bank.strip() or not account.strip():
            raise ValueError(f"write the {side} as bank_account, like 0011128_8045F4500")
    if not payment["paid"] > 0:
        raise ValueError("the amount must be more than 0")
    name, folder = f"{uuid.uuid4().hex}.json", Path(folder)
    tmp = folder / "inbox" / (name + ".tmp")
    tmp.write_text(json.dumps(payment), encoding="utf-8")
    os.replace(tmp, folder / "inbox" / name)
    until = time.time() + wait
    while time.time() < until:
        reply = _read(folder / "outbox" / name, None)
        if reply:
            if "error" in reply:
                raise ValueError(f"the model could not score it ({reply['error']})")
            return reply
        time.sleep(0.1)
    (folder / "inbox" / name).unlink(missing_ok=True)
    raise ValueError("the replay did not answer in time. Try again")


def cases(folder, run, decisions=None):
    """Linked alerts as cases, the one with the newest alert first, each with its latest decision."""
    alerts = {a["id"]: a for a in _lines(Path(folder) / "alerts.jsonl")}
    if not alerts:
        return []
    decided = {}
    for d in _lines(Path(folder) / "decisions.jsonl") if decisions is None else decisions:
        if d["run"] == run:
            for a in d["alerts"]:
                decided[a] = d
    out = []
    for ids in group_alerts([{"alert_id": i, "transaction": a, "model": {"score": a["model_score"]}} for i, a in alerts.items()]):
        last = max((decided[i] for i in ids if i in decided), key=lambda d: d["at"], default=None)
        out.append({"key": ids[0], "alerts": [alerts[i] for i in ids], "top": max(alerts[i]["model_score"] for i in ids),
                    "decision": last, "new": [i for i in ids if i not in decided] if last else []})
    return sorted(out, key=lambda c: (c["alerts"][-1]["time"], c["alerts"][-1]["id"]), reverse=True)


def find(all_cases, alert_id):
    """The case an alert is in now. Cases can join together as alerts arrive, so look by alert, not by key."""
    return next((c for c in all_cases if any(a["id"] == alert_id for a in c["alerts"])), None)


def main_account(alerts):
    """The account in the most alerts of a case."""
    return Counter(x for a in alerts for x in {a["from"], a["to"]}).most_common(1)[0][0]


def facts(alerts):
    """Plain statements worked out from the alerts themselves. No AI, no verdict."""
    hub = main_account(alerts)
    out, into = {a["to"] for a in alerts if a["from"] == hub} - {hub}, {a["from"] for a in alerts if a["to"] == hub} - {hub}
    plural = lambda n, word: f"{n} {word}" + ("" if n == 1 else "s")
    lines = []
    if len(alerts) > 1:
        minutes = (datetime.fromisoformat(alerts[-1]["time"]) - datetime.fromisoformat(alerts[0]["time"])).total_seconds() / 60
        span = f"{minutes / 60:.0f} hours" if minutes >= 90 else plural(int(minutes), "minute")
        lines.append(f"{len(alerts)} alerts over {span}.")
    if out:
        lines.append(f"`{hub}` sent flagged payments to {plural(len(out), 'account')}.")
    if into:
        lines.append(f"`{hub}` received flagged payments from {plural(len(into), 'account')}.")
    money = sorted({a["paid"].split(" ", 1)[1] for a in alerts})
    if len(money) > 1:
        lines.append(f"{len(money)} currencies: {', '.join(money)}.")
    lines.append("Payment type: " + ", ".join(f"{k} ({n})" for k, n in Counter(a["format"] for a in alerts).most_common()) + ".")
    return lines


def decide(folder, run, case, decision, reviewer, reason, keep=None):
    """Record a person's decision on every alert in the case so far. Earlier decisions are kept.
    With `keep`, a list, it is added there instead of to the file."""
    if decision not in DECISIONS:
        raise ValueError(f"decision must be one of {DECISIONS}")
    if not reviewer.strip() or not reason.strip():
        raise ValueError("a decision needs your name and a reason")
    line = {"run": run, "alerts": [a["id"] for a in case["alerts"]], "decision": decision, "reviewer": reviewer.strip(),
            "reason": reason.strip(), "at": datetime.now(timezone.utc).isoformat(timespec="microseconds")}
    if keep is not None:
        keep.append(line)
        return line
    with open(Path(folder) / "decisions.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(line) + "\n")
    return line
