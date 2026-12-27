"""The AI investigator for the live screen. It sees only what had happened by the replay's clock.

The live screen starts this in the background: python src/live_ai.py --folder reports/live --ledger data/ledger.db --job NAME
It is version B (agent.py), unchanged: the same instructions, model, lookups and self-check. What differs is the
evidence, which is built from the ledger as it stood at that moment, and that nothing later can be looked up.
Needs GROQ_API_KEY. Progress is saved after every step, so a job stopped by the free limit can carry on.
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from ledger import TIME, Ledger

DAY = 1440
SHOW = 16
WORKING = ("queued", "working")


def groq_key():
    """The key from this window, or on Windows the one saved with setx, even if this window is older."""
    key = os.environ.get("GROQ_API_KEY")
    if not key and sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                key = winreg.QueryValueEx(k, "GROQ_API_KEY")[0]
        except OSError:
            pass
    return key or None


# ---------- evidence as it stood at one moment ----------
class LedgerAt(Ledger):
    """The ledger as it was at `now`: later payments don't exist, whatever is asked."""

    def __init__(self, db, now):
        super().__init__(db)
        self.now = self._minute(now, None)

    def _open(self):
        con = sqlite3.connect(self.db.resolve().as_uri() + "?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        if hasattr(self, "now"):  # a temporary view called tx hides the real table from every query
            con.execute(f"CREATE TEMP VIEW tx AS SELECT * FROM main.tx WHERE t <= {int(self.now)}")
        return closing(con)


def build_pack(ledger, alert, alerts, scored, threshold):
    """An evidence pack in the same form as alerts.py makes, from the ledger as it stood."""
    score = {a["id"]: a["model_score"] for a in alerts}
    at = int(alert["id"][1:])
    with ledger._open() as con:
        me = ledger._row(con, alert["id"])
        s, r, t = me["sender"], me["receiver"], me["t"]

        def show(row):
            return {**ledger._show(con, row), "model_score": score.get(f"T{row['id']}", "below the alert level")}

        def group(side, account, lo, hi, newest):
            where = f"FROM tx WHERE {side} = ? AND t >= ? AND t < ? "
            total = con.execute("SELECT COUNT(*) " + where, (account, lo, hi)).fetchone()[0]
            rows = con.execute("SELECT * " + where + f"ORDER BY id {'DESC' if newest else ''} LIMIT {SHOW}", (account, lo, hi)).fetchall()
            return {"total": total, "shown": [show(x) for x in rows]}

        before = {name: group(side, account, t - DAY, t, True) for name, side, account in (
            ("sender_sent", "sender", s), ("sender_received", "receiver", s), ("receiver_sent", "sender", r), ("receiver_received", "receiver", r))}
        after = {name: group("sender", account, t + 1, t + DAY + 1, False) for name, account in (("receiver_sent", r), ("sender_sent", s))}
        same = con.execute("SELECT * FROM tx WHERE t = ? AND id != ? AND (sender IN (?, ?) OR receiver IN (?, ?)) ORDER BY id",
                           (t, at, s, r, s, r)).fetchall()
        one = lambda sql, *args: con.execute(sql, args).fetchone()
        n, paid = one("SELECT COUNT(*), SUM(paid) FROM tx WHERE sender = ? AND paid_currency = ? AND t >= ? AND t < ?",
                      s, me["paid_currency"], t - DAY, t)
        came = one("SELECT SUM(received) FROM tx WHERE receiver = ? AND received_currency = ? AND t >= ? AND t < ?",
                   s, me["paid_currency"], t - DAY, t)[0]
        pair = one("SELECT COUNT(*) FROM tx WHERE sender = ? AND receiver = ? AND t >= ? AND t < ?", s, r, t - DAY, t)[0]
    bank = lambda account: account.split("_", 1)[0]
    return {
        "alert_id": alert["id"], "transaction": dict(alert),
        # Every payment above the alert level is an alert, so counting alerts gives the rank among all payments so far.
        "model": {"score": alert["model_score"], "threshold": round(threshold, 4),
                  "rank": 1 + sum(v > alert["model_score"] for v in score.values()), "out_of": scored},
        "features": {
            "evidence_ends_at": f"{ledger._time(ledger.now)}; nothing later has happened yet, so the hours after the alert may be incomplete",
            "same_bank": bank(alert["from"]) == bank(alert["to"]), "self_transfer": s == r,
            "currency_change": me["paid_currency"] != me["received_currency"], "round_amount": me["paid"] % 100 == 0,
            "hour": datetime.strptime(alert["time"], TIME).hour,
            "sender_sent_24h": before["sender_sent"]["total"], "sender_received_24h": before["sender_received"]["total"],
            "receiver_received_24h": before["receiver_received"]["total"], "receiver_sent_24h": before["receiver_sent"]["total"],
            "same_pair_24h": pair, "sender_average_payment_24h": round(paid / n, 2) if n else None,
            "money_into_sender_24h_same_currency": round(came or 0, 2)},
        "before": before, "during": {"same_minute": {"total": len(same), "shown": _shown(ledger, same[:SHOW], score)}},
        "after": after}


def _shown(ledger, rows, score):
    with ledger._open() as con:
        return [{**ledger._show(con, x), "model_score": score.get(f"T{x['id']}", "below the alert level")} for x in rows]


# ---------- jobs, shared with the live screen through files ----------
def path(folder, name):
    return Path(folder) / "ai" / f"{name}.json"


def read(folder, name):
    from live_store import _read
    job = _read(path(folder, name), None)
    if job and job["state"] in WORKING and time.time() - job.get("updated", 0) > 420:  # one request can wait minutes
        job["state"] = "failed"
        job["message"] = "The AI stopped without finishing. Press the button to carry on."
    return job


def write(folder, name, job):
    from live_store import _swap
    p = path(folder, name)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({**job, "updated": time.time()}), encoding="utf-8")
    _swap(tmp, p)


def job_name(run, case):
    return "".join(c for c in f"{run}_{case['key']}" if c.isalnum() or c == "_")


def start(folder, ledger, status, case):
    """Investigate a case in the background. A job stopped half-way carries on; a finished one starts again with what is known now."""
    name = job_name(status.get("run"), case)
    old = read(folder, name)
    if old and old["state"] in WORKING:
        raise ValueError("the AI is already working on this case")
    if old and old["state"] in ("waiting", "failed") and old.get("progress"):
        job = {**old, "state": "queued", "message": ""}
    else:
        job = {"state": "queued", "as_of": status["time"], "scored": status["scored"], "threshold": status["threshold"],
               "alert": max(case["alerts"], key=lambda a: a["model_score"])["id"], "alerts": case["alerts"], "progress": None, "message": ""}
    write(folder, name, job)
    with open(path(folder, name).with_suffix(".log"), "a", encoding="utf-8") as log:
        subprocess.Popen([sys.executable, "-u", str(Path(__file__)), "--folder", str(folder), "--ledger", str(ledger), "--job", name],
                         stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env={**os.environ, "GROQ_API_KEY": groq_key() or ""},
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return name


def work(folder, ledger, name, post=None, wait=20):
    """Do one job from start to finish, or as far as the free limit allows."""
    job = read(folder, name)

    def save(state="working", **more):
        job.update(state=state, **more)
        write(folder, name, job)

    save()
    try:
        from agent import Agent, Lookups
        from investigator import QuotaExceeded, _post_json
    except ImportError as e:
        return save("failed", message=f"A package is missing ({e.name}). Run: pip install -r requirements.txt")

    class LiveLookups(Lookups):
        def run(self, alert_id, tool, args):
            return super().run(alert_id, tool, args).replace("THE WHOLE PERIOD, about 10 days and including after the alert",
                                                             f"EVERYTHING ON RECORD UP TO {job['as_of']}, including after the alert")

    send = post or _post_json

    def beat(*args):  # tell the screen we are alive before each request
        save()
        return send(*args)

    try:
        books = LedgerAt(ledger, job["as_of"])
        alerts = {a["id"]: a for a in job["alerts"]}
        packs = [{"alert_id": i, "transaction": a, "model": {"score": a["model_score"]}} for i, a in alerts.items()]
        pack = build_pack(books, alerts[job["alert"]], list(alerts.values()), job["scored"], job["threshold"])
        if len(alerts) > 1:
            pack["features"]["linked_alerts_in_this_case"] = len(alerts)
        agent = Agent(LiveLookups(books, packs), os.environ.get("GROQ_API_KEY"), post=beat, wait=wait)
        result = agent.case(pack, job["progress"], lambda s: save(progress=json.loads(json.dumps(s))))
        save("done", result=result, created=datetime.now(timezone.utc).isoformat(timespec="seconds"), progress=None)
    except QuotaExceeded:
        save("waiting", message="Groq's free limit is used up for now. Progress is saved: press the button later to carry on.")
    except TimeoutError:
        save("waiting", message="Groq didn't reply in time. Progress is saved: press the button to carry on.")
    except urllib.error.HTTPError as e:
        why = {401: "Groq didn't accept the API key.", 403: "Groq refused the connection. A VPN can cause this."}
        save("failed", message=why.get(e.code, f"Groq answered with error {e.code}."))
    except urllib.error.URLError:
        save("failed", message="Couldn't reach Groq. Check the internet connection.")
    except Exception as e:
        print(f"{type(e).__name__}: {e}")
        save("failed", message=f"The report couldn't be used ({e}). Press the button to try again.")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", required=True)
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--job", required=True)
    args = ap.parse_args(argv)
    if not os.environ.get("GROQ_API_KEY"):
        write(args.folder, args.job, {**read(args.folder, args.job), "state": "failed", "message": "No Groq API key was found."})
        return
    work(args.folder, args.ledger, args.job)


if __name__ == "__main__":
    main()
