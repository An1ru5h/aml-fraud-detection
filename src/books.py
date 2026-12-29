"""Your own payments and alerts, in one small database that the API, the MCP server and the AI can read.

Each payment keeps your id. Inside, payments also get a short id like T12, which is what the AI sees and cites;
everything that leaves the API or the MCP server is translated back to your ids.
"""
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from groups import group_alerts
from ledger import AMOUNT, ROOT, TIME, TX_ID, Ledger

BOOKS = ROOT / "data" / "mine" / "books.db"
EPOCH = datetime(1970, 1, 1)
REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
DAY, SHOW = 1440, 16
FIELDS = ("time", "sender", "receiver", "amount", "currency", "received_amount", "received_currency", "type")

SCHEMA = """
CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY, name TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS info (base TEXT, n INTEGER);
CREATE TABLE IF NOT EXISTS tx (id INTEGER PRIMARY KEY, t INTEGER, sender INTEGER, receiver INTEGER, paid REAL, paid_currency TEXT,
                               received REAL, received_currency TEXT, format TEXT);
CREATE TABLE IF NOT EXISTS ref (id INTEGER PRIMARY KEY, ref TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS alert (id INTEGER PRIMARY KEY, score REAL, reason TEXT);
CREATE TABLE IF NOT EXISTS job (id INTEGER PRIMARY KEY, state TEXT, message TEXT, progress TEXT, result TEXT, updated TEXT);
CREATE INDEX IF NOT EXISTS tx_out ON tx (sender, t);
CREATE INDEX IF NOT EXISTS tx_in ON tx (receiver, t);
"""


class Conflict(ValueError):
    """The same id was sent again with different details."""


def clean(text, limit=64):
    """One short line. These words are shown to an AI, so nothing may pose as a new line or column of evidence."""
    text = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f|]", " ", str(text))).strip()
    if len(text) > limit:
        raise ValueError(f"'{text[:30]}...' is longer than {limit} characters")
    return re.sub(r"\bT(?=\d+\b)", "T_", text)  # T12 is how payments are named inside, so an account T12 becomes T_12


def account_name(text):
    name = clean(text)
    if not name or name.lower() == "nan":
        raise ValueError("an account is empty")
    return name


def parse_time(value):
    """A datetime or ISO text to minutes since 1970. Times with a zone are turned into UTC."""
    t = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if t.tzinfo:
        t = t.astimezone(timezone.utc).replace(tzinfo=None)
    return int((t - EPOCH).total_seconds() // 60)


def tidy(p):
    """Check one payment and put it in the form the database holds."""
    ref = str(p["id"]).strip()
    if not REF.fullmatch(ref):
        raise ValueError(f"id '{ref[:40]}' must be 1 to 64 letters, digits or _ . : -")
    try:
        t = parse_time(p["time"])
    except ValueError:
        raise ValueError(f"'{p['time']}' is not a time like 2026-12-28T09:30") from None
    paid = float(p["amount"])
    received = float(p["received_amount"]) if p.get("received_amount") is not None else paid
    if not (0 < paid < 1e15 and 0 < received < 1e15):
        raise ValueError("amounts must be more than 0")
    currency = clean(p["currency"], 32)
    if not currency:
        raise ValueError("the currency is empty")
    return (ref, t, account_name(p["sender"]), account_name(p["receiver"]), round(paid, 2), currency, round(received, 2),
            clean(p.get("received_currency") or currency, 32), clean(p.get("type") or "not given", 40))


class Books(Ledger):
    def __init__(self, db=BOOKS, create=False):
        self.db = Path(db)
        if create:
            self.db.parent.mkdir(parents=True, exist_ok=True)
            with self._write() as con:
                con.executescript(SCHEMA)
                if not con.execute("SELECT 1 FROM info").fetchone():
                    con.execute("INSERT INTO info VALUES (?, 0)", (EPOCH.strftime(TIME),))
                con.commit()
        elif not self.db.exists():
            raise FileNotFoundError(f"{self.db} is missing. Load your payments first: python aml.py load payments.csv --alerts alerts.csv")
        super().__init__(self.db)

    def _write(self):
        return closing(sqlite3.connect(self.db, timeout=30))

    def _account(self, con, name):
        row = con.execute("SELECT id FROM account WHERE name = ?", (clean(name),)).fetchone()
        if row is None:
            raise ValueError(f"no account '{name}'")
        return row["id"]

    def activity(self, account, *args, **kw):
        return super().activity(clean(account), *args, **kw)

    def summary(self, account, *args, **kw):
        return super().summary(clean(account), *args, **kw)

    # ---------- adding ----------
    def add_payments(self, payments):
        """Add payments, all or none. Sending the same payment twice is fine; changing one is refused."""
        rows = []
        for i, p in enumerate(payments, 1):
            try:
                rows.append(tidy(p))
            except (ValueError, TypeError, KeyError) as e:
                raise ValueError(f"payment {i} ({p.get('id', 'no id')}): {e}") from None
        new = 0
        with self._write() as con:
            con.execute("BEGIN IMMEDIATE")
            top = con.execute("SELECT COALESCE(MAX(id), 0) FROM ref").fetchone()[0]
            con.executemany("INSERT OR IGNORE INTO account (name) VALUES (?)", ((n,) for r in rows for n in r[2:4]))
            for ref, t, sender, receiver, *rest in rows:
                s, r = (con.execute("SELECT id FROM account WHERE name = ?", (n,)).fetchone()[0] for n in (sender, receiver))
                details = (t, s, r, *rest)
                old = con.execute("SELECT t, sender, receiver, paid, paid_currency, received, received_currency, format FROM ref JOIN tx USING (id) "
                                  "WHERE ref = ?", (ref,)).fetchone()
                if old:
                    if old != details:
                        raise Conflict(f"payment {ref} is already stored with different details")
                    continue
                top += 1
                new += 1
                con.execute("INSERT INTO ref VALUES (?, ?)", (top, ref))
                con.execute("INSERT INTO tx VALUES (?,?,?,?,?,?,?,?,?)", (top, *details))
            con.execute("UPDATE info SET n = n + ?", (new,))
            con.commit()
        return {"added": new, "already_stored": len(rows) - new}

    def add_alerts(self, alerts):
        """Alerts point at payments that are already stored. Sending one again updates its score and reason."""
        rows = []
        for a in alerts:
            score = a.get("score")
            if score is not None and not abs(float(score)) < 1e12:
                raise ValueError(f"the score of {a['payment_id']} is not a number")
            rows.append((self.inside(a["payment_id"]), None if score is None else float(score), clean(a.get("reason") or "", 200)))
        with self._write() as con:
            con.executemany("INSERT INTO alert VALUES (?,?,?) ON CONFLICT (id) DO UPDATE SET score = excluded.score, reason = excluded.reason",
                            ((int(i[1:]), s, r) for i, s, r in rows))
            con.commit()
        return len(rows)

    def has(self, ref, sender):
        with self._open() as con:
            return bool(con.execute("SELECT 1 FROM ref JOIN tx USING (id) JOIN account ON account.id = tx.sender WHERE ref = ? AND name = ?",
                                    (ref, sender)).fetchone())

    def clear(self):
        """Delete every payment, alert and report. Refused while the AI is working on one."""
        with self._write() as con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("SELECT 1 FROM job WHERE state IN ('queued', 'working')").fetchone():
                raise Conflict("The AI is still writing a report. Wait for it to finish, then try again.")
            there = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            for table in ("tx", "ref", "alert", "job", "account", "scanned"):
                if table in there:
                    con.execute(f"DELETE FROM {table}")
            con.execute("UPDATE info SET n = 0")
            con.commit()
            con.execute("VACUUM")  # so the deleted payments are gone from the file too

    # ---------- your ids and ours ----------
    def inside(self, ref):
        with self._open() as con:
            row = con.execute("SELECT id FROM ref WHERE ref = ?", (str(ref).strip(),)).fetchone()
        if row is None:
            raise LookupError(f"no payment '{ref}'")
        return f"T{row['id']}"

    def outside(self, data):
        """Translate T-ids back to yours, in any result or report."""
        with self._open() as con:
            def swap(m):
                row = con.execute("SELECT ref FROM ref WHERE id = ?", (int(m[0][1:]),)).fetchone()
                return row["ref"] if row else m[0]

            def walk(x):
                if isinstance(x, dict):
                    return {k: walk(v) for k, v in x.items()}
                if isinstance(x, (list, tuple)):
                    return [walk(v) for v in x]
                return TX_ID.sub(swap, x) if isinstance(x, str) else x
            return walk(data)

    # ---------- alerts and cases ----------
    def packs(self, newest=False):
        """Every alert, best score first or newest first, in the light form that grouping needs."""
        with self._open() as con:
            order = "tx.t DESC, tx.id DESC" if newest else "alert.score IS NULL, alert.score DESC, tx.t, tx.id"
            rows = con.execute(f"""SELECT tx.*, s.name AS s_name, r.name AS r_name, alert.score, alert.reason FROM alert JOIN tx USING (id)
                                  JOIN account s ON s.id = tx.sender JOIN account r ON r.id = tx.receiver
                                  ORDER BY {order}""").fetchall()
        out = []
        for x in rows:
            tx = {"id": f"T{x['id']}", "time": self._time(x["t"]), "from": x["s_name"], "to": x["r_name"],
                  "paid": f"{x['paid']:,.2f} {x['paid_currency']}", "format": x["format"]}
            if (x["paid"], x["paid_currency"]) != (x["received"], x["received_currency"]):
                tx["received"] = f"{x['received']:,.2f} {x['received_currency']}"
            out.append({"alert_id": tx["id"], "transaction": tx, "model": {"score": x["score"] or 0}, "score": x["score"], "reason": x["reason"]})
        return out

    def case(self, alert_id, hours=24):
        """The alerts linked to this one by a shared account, oldest first."""
        packs = {p["alert_id"]: p for p in self.packs()}
        if alert_id not in packs:
            raise LookupError("that payment has no alert")
        group = next(g for g in group_alerts(list(packs.values()), hours) if alert_id in g)
        return [{**packs[a]["transaction"], "score": packs[a]["score"], "reason": packs[a]["reason"]} for a in group]

    def latest(self, limit=20):
        """The newest payments, whether or not they have an alert."""
        with self._open() as con:
            also = {x["id"] for x in con.execute("SELECT id FROM alert")}
            total, last = con.execute("SELECT COUNT(*), MAX(t) FROM tx").fetchone()
            rows = con.execute("SELECT * FROM tx ORDER BY t DESC, id DESC LIMIT ?", (max(1, min(limit, 100)),)).fetchall()
            return {"payments_stored": total, "records_end": self._time(last) if total else None,
                    "payments": [{**self._show(con, r), "has_alert": r["id"] in also} for r in rows]}

    def evidence(self, alert_id):
        """What happened around an alert: both accounts' payments in the 24 hours before and after, and in the same minute."""
        with self._open() as con:
            me = self._row(con, alert_id)
            alert = con.execute("SELECT * FROM alert WHERE id = ?", (me["id"],)).fetchone()
            if alert is None:
                raise LookupError("that payment has no alert")
            s, r, t = me["sender"], me["receiver"], me["t"]
            also = {x["id"] for x in con.execute("SELECT id FROM alert")}

            def show(row):
                return {**self._show(con, row), "has_alert": row["id"] in also}

            def group(side, account, lo, hi, order):
                where = f"FROM tx WHERE {side} = ? AND t >= ? AND t < ? "
                total = con.execute("SELECT COUNT(*) " + where, (account, lo, hi)).fetchone()[0]
                return {"total": total, "shown": [show(x) for x in con.execute(
                    "SELECT * " + where + f"ORDER BY t {order}, id {order} LIMIT {SHOW}", (account, lo, hi)).fetchall()]}

            before = {k: group(side, a, t - DAY, t, "DESC") for k, side, a in (
                ("sender_sent", "sender", s), ("sender_received", "receiver", s), ("receiver_sent", "sender", r), ("receiver_received", "receiver", r))}
            after = {k: group("sender", a, t + 1, t + DAY + 1, "ASC") for k, a in (("receiver_sent", r), ("sender_sent", s))}
            same = con.execute("SELECT * FROM tx WHERE t = ? AND id != ? AND (sender IN (?, ?) OR receiver IN (?, ?)) ORDER BY id",
                               (t, me["id"], s, r, s, r)).fetchall()
            pair = con.execute("SELECT COUNT(*) FROM tx WHERE sender = ? AND receiver = ? AND t < ?", (s, r, t)).fetchone()[0]
            first, last = con.execute("SELECT MIN(t), MAX(t) FROM tx").fetchone()
            return {"alert_id": alert_id, "transaction": show(me), "score": alert["score"], "reason": alert["reason"],
                    "facts": {"earlier_payments_from_this_sender_to_this_receiver": pair, "currency_change": me["paid_currency"] != me["received_currency"],
                              "records_start": self._time(first), "records_end": self._time(last)},
                    "before": before, "during": {"same_minute": {"total": len(same), "shown": [show(x) for x in same[:SHOW]]}}, "after": after}

    def check_text(self, text):
        """Check the ids and amounts in a report written with your own ids."""
        words = {w.strip(".:-_") for w in re.findall(r"[A-Za-z0-9_.:-]+", text)}
        shape = lambda w: re.sub(r"\d", "9", w)
        with self._open() as con:
            real = [r for w in words for r in con.execute("SELECT ref, paid, received FROM ref JOIN tx USING (id) WHERE ref = ?", (w,))]
            shapes = {shape(r["ref"]) for r in con.execute("SELECT ref FROM ref ORDER BY id LIMIT 5000")}
        found = {r["ref"] for r in real}
        missing = sorted(w for w in words - found if shape(w) in shapes and re.search(r"\d", w) and not AMOUNT.fullmatch(w))
        known = {round(r[k], 2) for r in real for k in ("paid", "received")}
        amounts = sorted(set(AMOUNT.findall(text)))
        unmatched = [a for a in amounts if round(float(a.replace(",", "")), 2) not in known]
        return {"payments_found": sorted(found), "look_like_ids_but_do_not_exist": missing, "amounts_not_in_cited_payments": unmatched,
                "ok": bool(found) and not missing and not unmatched,
                "note": "An unmatched amount may be a total. This checks ids and amounts, not whether the reasoning is right."}

    # ---------- AI jobs ----------
    def job(self, alert_id):
        with self._open() as con:
            row = con.execute("SELECT * FROM job WHERE id = ?", (int(alert_id[1:]),)).fetchone()
        return dict(row) if row else None

    def save_job(self, alert_id, state, message="", progress=None, result=None):
        with self._write() as con:
            con.execute("INSERT OR REPLACE INTO job VALUES (?,?,?,?,?,?)", (int(alert_id[1:]), state, message, progress, result,
                                                                           datetime.now(timezone.utc).isoformat(timespec="seconds")))
            con.commit()

    def stop_unfinished_jobs(self):
        with self._write() as con:
            con.execute("UPDATE job SET state = 'waiting', message = 'The server was restarted. Ask again to carry on.' WHERE state IN ('queued', 'working')")
            con.commit()
