"""A small read-only database of the transactions, and the tools an AI uses to look things up.

Build it once:  python src/ledger.py data/HI-Small_Trans.csv
It writes data/ledger.db. The laundering labels are never copied in, so nothing that
reads the ledger can see the answers.
"""
import argparse
import os
import re
import sqlite3
from collections import deque
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "ledger.db"
TIME = "%Y-%m-%d %H:%M"
AMOUNT = re.compile(r"(?<![\d,.])\d[\d,]*\.\d{2}(?!\d)")
TX_ID = re.compile(r"\bT\d+\b")
SIMILAR = 0.10  # amounts within 10% count as similar


def build(csv, db=DB):
    """Ids match alerts.py: T{row}, after the same loading, sorting and trimming."""
    import pandas as pd
    from data import drop_thin_tail, load

    df, _ = drop_thin_tail(load(csv))
    n = len(df)
    codes, accounts = pd.factorize(pd.concat([df["sender"], df["receiver"]], ignore_index=True))
    base = df["timestamp"].min()
    rows = pd.DataFrame({
        "id": range(n), "t": ((df["timestamp"] - base).dt.total_seconds() // 60).astype("int64"),
        "sender": codes[:n], "receiver": codes[n:],
        "paid": df["amount_paid"], "paid_currency": df["payment_currency"].astype(str),
        "received": df["amount_received"], "received_currency": df["receiving_currency"].astype(str),
        "format": df["payment_format"].astype(str),
    })
    del df
    db = Path(db)
    tmp = db.with_suffix(".tmp")
    with closing(sqlite3.connect(tmp)) as con:
        con.executescript("""
            PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;
            DROP TABLE IF EXISTS tx; DROP TABLE IF EXISTS account; DROP TABLE IF EXISTS info;
            CREATE TABLE account (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE info (base TEXT, n INTEGER);
            CREATE TABLE tx (id INTEGER PRIMARY KEY, t INTEGER, sender INTEGER, receiver INTEGER,
                             paid REAL, paid_currency TEXT, received REAL, received_currency TEXT,
                             format TEXT);""")
        con.execute("INSERT INTO info VALUES (?, ?)", (base.strftime(TIME), n))
        con.executemany("INSERT INTO account VALUES (?, ?)", enumerate(map(str, accounts)))
        for start in range(0, n, 200_000):
            con.executemany("INSERT INTO tx VALUES (?,?,?,?,?,?,?,?,?)",
                            rows.iloc[start:start + 200_000].itertuples(index=False, name=None))
        con.executescript("""
            CREATE UNIQUE INDEX account_name ON account (name);
            CREATE INDEX tx_out ON tx (sender, t); CREATE INDEX tx_in ON tx (receiver, t);""")
        con.commit()
    os.replace(tmp, db)
    return n


class Ledger:
    """Read-only lookups. Bad input raises ValueError with a message the AI can act on."""

    def __init__(self, db=DB):
        self.db = Path(db)
        if not self.db.exists():
            raise FileNotFoundError(f"{self.db} is missing. Run: python src/ledger.py data/HI-Small_Trans.csv")
        with self._open() as con:
            base, self.n = con.execute("SELECT base, n FROM info").fetchone()
        self.base = datetime.strptime(base, TIME)

    def _open(self):  # a connection per call, so calls from different threads are safe
        con = sqlite3.connect(self.db.resolve().as_uri() + "?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        return closing(con)

    # ---------- helpers ----------
    def _time(self, t):
        return (self.base + timedelta(minutes=t)).strftime(TIME)

    def _minute(self, text, default):
        if not text:
            return default
        try:
            return int((datetime.strptime(text, TIME) - self.base).total_seconds() // 60)
        except ValueError:
            raise ValueError(f"'{text}' is not a time like 2022-09-09 08:30") from None

    def _account(self, con, name):
        row = con.execute("SELECT id FROM account WHERE name = ?", (name.strip(),)).fetchone()
        if row is None:
            raise ValueError(f"no account '{name}'. Accounts are written bank_account, like 0011128_8045F4500")
        return row["id"]

    def _row(self, con, tx_id):
        if not re.fullmatch(r"T\d{1,12}", tx_id.strip()):
            raise ValueError(f"'{tx_id}' is not a transaction id like T4976577")
        row = con.execute("SELECT * FROM tx WHERE id = ?", (int(tx_id.strip()[1:]),)).fetchone()
        if row is None:
            raise ValueError(f"no transaction {tx_id}")
        return row

    def _show(self, con, r):
        name = lambda i: con.execute("SELECT name FROM account WHERE id = ?", (i,)).fetchone()[0]
        out = {"id": f"T{r['id']}", "time": self._time(r["t"]), "from": name(r["sender"]), "to": name(r["receiver"]),
               "paid": f"{r['paid']:,.2f} {r['paid_currency']}", "format": r["format"]}
        if (r["paid"], r["paid_currency"]) != (r["received"], r["received_currency"]):
            out["received"] = f"{r['received']:,.2f} {r['received_currency']}"
        return out

    # ---------- tools ----------
    def transaction(self, tx_id):
        with self._open() as con:
            return self._show(con, self._row(con, tx_id))

    def activity(self, account, start=None, end=None, direction="both", limit=30):
        """An account's transactions, oldest first."""
        where = {"out": "sender = :a", "in": "receiver = :a", "both": "(sender = :a OR receiver = :a)"}
        if direction not in where:
            raise ValueError("direction must be out, in or both")
        with self._open() as con:
            args = {"a": self._account(con, account), "s": self._minute(start, 0),
                    "e": self._minute(end, 10**9), "n": max(1, min(int(limit), 100))}
            clause = f"FROM tx WHERE {where[direction]} AND t BETWEEN :s AND :e"
            total = con.execute(f"SELECT COUNT(*) {clause}", args).fetchone()[0]
            rows = con.execute(f"SELECT * {clause} ORDER BY t, id LIMIT :n", args).fetchall()
            return {"account": account, "total": total, "shown": [self._show(con, r) for r in rows]}

    def summary(self, account, start=None, end=None):
        """Who an account deals with and how much, per currency. Payments to itself are kept apart."""
        with self._open() as con:
            args = {"a": self._account(con, account), "s": self._minute(start, 0), "e": self._minute(end, 10**9)}

            def side(me, other, amount, currency):
                clause = f"FROM tx WHERE {me} = :a AND {other} != :a AND t BETWEEN :s AND :e"
                count, people, first, last = con.execute(
                    f"SELECT COUNT(*), COUNT(DISTINCT {other}), MIN(t), MAX(t) {clause}", args).fetchone()
                money = con.execute(f"SELECT {currency} c, SUM({amount}) s {clause} GROUP BY 1 ORDER BY 2 DESC", args)
                top = con.execute(f"SELECT account.name n, COUNT(*) k {clause.replace('FROM tx', f'FROM tx JOIN account ON account.id = {other}')}"
                                  " GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 5", args)
                largest = con.execute(f"SELECT * {clause} ORDER BY {amount} DESC, id LIMIT 3", args).fetchall()
                return {"transactions": count, "different_accounts": people,
                        "totals": [f"{r['s']:,.2f} {r['c']}" for r in money],
                        "most_frequent": [{"account": r["n"], "transactions": r["k"]} for r in top],
                        "largest": [self._show(con, r) for r in largest],
                        "first": self._time(first) if count else None, "last": self._time(last) if count else None}

            to_self = con.execute("SELECT COUNT(*) FROM tx WHERE sender = :a AND receiver = :a "
                                  "AND t BETWEEN :s AND :e", args).fetchone()[0]
            # Payers with no other payee anywhere in the data, not just in the chosen dates.
            only_here = con.execute(
                """SELECT COUNT(*) FROM (SELECT DISTINCT sender s FROM tx WHERE receiver = :a AND sender != :a
                   AND t BETWEEN :s AND :e) p WHERE NOT EXISTS
                   (SELECT 1 FROM tx WHERE sender = p.s AND receiver NOT IN (:a, p.s))""", args).fetchone()[0]
            paid_in = side("receiver", "sender", "received", "received_currency")
            paid_in["payers_who_paid_no_one_else"] = only_here
            return {"account": account, "paid_out": side("sender", "receiver", "paid", "paid_currency"),
                    "paid_in": paid_in, "payments_to_itself": to_self,
                    "note": "largest compares amounts without converting currencies."}

    def trace(self, tx_id, direction="forward", hours=24, hops=3, branch=4):
        """Follow money on from a transaction, or back to where it may have come from."""
        if direction not in ("forward", "backward"):
            raise ValueError("direction must be forward or backward")
        hours, hops, branch = max(1, min(hours, 168)), max(1, min(int(hops), 5)), max(1, min(int(branch), 8))
        forward, window = direction == "forward", int(hours * 60)
        with self._open() as con:
            start = self._row(con, tx_id)
            origin = start["sender"] if forward else start["receiver"]
            seen, links, queue = {start["id"]}, [], deque([(start, 1)])
            while queue and len(links) < 60:
                prev, hop = queue.popleft()
                if forward:
                    found = con.execute("SELECT * FROM tx WHERE sender = ? AND t BETWEEN ? AND ?",
                                        (prev["receiver"], prev["t"], prev["t"] + window)).fetchall()
                    have, cur, amt, ccy = prev["received"], prev["received_currency"], "paid", "paid_currency"
                else:
                    found = con.execute("SELECT * FROM tx WHERE receiver = ? AND t BETWEEN ? AND ?",
                                        (prev["sender"], prev["t"] - window, prev["t"])).fetchall()
                    have, cur, amt, ccy = prev["paid"], prev["paid_currency"], "received", "received_currency"
                found = [r for r in found if r["id"] not in seen]

                def gap(r):  # how far the amount is from the money being followed; other currencies last
                    return abs(r[amt] - have) / max(have, 0.01) if r[ccy] == cur else float("inf")

                found.sort(key=lambda r: (gap(r), abs(r["t"] - prev["t"]), r["id"]))
                for r in found[:branch]:
                    if len(links) >= 60:
                        break
                    seen.add(r["id"])
                    end = r["receiver"] if forward else r["sender"]
                    links.append({
                        "hop": hop, "after" if forward else "leads_to": f"T{prev['id']}", **self._show(con, r),
                        "minutes_apart": abs(r["t"] - prev["t"]),
                        **({"order": "same minute, order unknown"} if r["t"] == prev["t"] else {}),
                        "similar_amount": gap(r) <= SIMILAR,
                        **({"back_to_start": True} if end == origin and r["sender"] != r["receiver"] else {}),
                        "other_candidates_not_shown": max(0, len(found) - branch),
                    })
                    if hop < hops:
                        queue.append((r, hop + 1))
            return {"start": self._show(con, start), "direction": direction, "links": links,
                    "stopped_at_60_links": len(links) >= 60,
                    "note": "A link means the timing fits. It does not prove it is the same money; "
                            "similar_amount makes it more likely."}

    def check_claims(self, text):
        """Check that every transaction id and amount in a text is real."""
        ids = sorted(set(TX_ID.findall(text)), key=lambda i: int(i[1:]))
        amounts = sorted(set(AMOUNT.findall(text)))
        with self._open() as con:
            real, missing = [], []
            for i in ids:
                try:
                    real.append(self._row(con, i))
                except ValueError:
                    missing.append(i)
        known = {round(r[k], 2) for r in real for k in ("paid", "received")}
        unmatched = [a for a in amounts if round(float(a.replace(",", "")), 2) not in known]
        return {"ids_checked": len(ids), "ids_that_do_not_exist": missing,
                "amounts_checked": len(amounts), "amounts_not_in_cited_transactions": unmatched,
                "ok": bool(ids) and not missing and not unmatched,
                "note": "An unmatched amount may be a total or belong to a transaction the text does not cite. "
                        "This checks ids and amounts only, not whether the reasoning is right."}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--db", default=str(DB))
    args = ap.parse_args()
    print("Building the ledger; this takes a minute or two")
    print(f"Saved {build(args.csv, args.db):,} transactions to", args.db)
