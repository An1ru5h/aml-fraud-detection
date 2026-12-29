"""Live use: take in new payments as they come, and raise an alert when one completes a pattern that a check calls suspicious.

These alerts are simple leads. In a test on IBM's synthetic data the checks flagged 4% of laundering payments and 0.6% of
normal ones, so they don't replace a bank's own detection. If you have a system that flags payments, send its alerts too.
"""
import re
import time
from pathlib import Path

import checking
import load_csv

FOUND = "Found by checks: "
SCORES = {1: 0.6, 2: 0.8}  # only an order to look at them in, not a chance of laundering


def scan(books, checks=None, most=None):
    """Check the payments that haven't been checked yet, oldest first. Each is judged on what was known at its time.
    Returns the payment ids that got an alert. Alerts from your own system are never changed."""
    checks = checking.load() if checks is None else checks
    with books._write() as con:
        con.execute("CREATE TABLE IF NOT EXISTS scanned (id INTEGER PRIMARY KEY)")
        con.commit()
        todo = [r[0] for r in con.execute("SELECT id FROM tx WHERE id NOT IN (SELECT id FROM scanned) ORDER BY t, id LIMIT ?", (most or -1,))]
    raised, seen = [], []

    def save(alert=None):  # saving is slow, so payments without an alert are saved together
        with books._write() as con:
            new = alert and con.execute("INSERT OR IGNORE INTO alert VALUES (?,?,?)", alert).rowcount
            con.executemany("INSERT OR IGNORE INTO scanned VALUES (?)", ((n,) for n in seen))
            con.commit()
        seen.clear()
        return new

    for i in todo:
        me, facts = f"T{i}", checking.run(books, f"T{i}", checks, live=True)["facts"]
        names = sorted({f["check"] for f in facts if f["points_to"] == "suspicious" and me in f["payments"] and not told(books, me, f)})
        seen.append(i)
        if names:
            score = SCORES.get(len(names), 0.9) - (0.2 if any(f["points_to"] == "ordinary" for f in facts) else 0)
            if save((i, round(score, 2), FOUND + ", ".join(names))):
                raised.append(me)
        elif len(seen) >= 100:
            save()
    save()
    return raised


def told(books, me, fact):
    """Has this pattern had its alert? One is enough, rather than one for every payment that adds to it."""
    ids = [int(p[1:]) for p in fact["payments"] if p != me]
    with books._open() as con:
        rows = con.execute(f"SELECT reason FROM alert WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
    return any(r[0].startswith(FOUND) and fact["check"] in r[0][len(FOUND):].split(", ") for r in rows)


def left(books):
    """How many payments haven't been checked yet."""
    with books._write() as con:
        con.execute("CREATE TABLE IF NOT EXISTS scanned (id INTEGER PRIMARY KEY)")
        return con.execute("SELECT COUNT(*) FROM tx WHERE id NOT IN (SELECT id FROM scanned)").fetchone()[0]


def describe(books, ids):
    """New alerts as text, each with the facts behind it."""
    packs, out = {p["alert_id"]: p for p in books.packs()}, []
    for a in ids:
        tx = packs[a]["transaction"]
        out.append(f"ALERT {a}  {tx['time']}  {tx['from']} -> {tx['to']}  {tx['paid']}")
        out += [f"   - [{f['points_to']}] {f['fact']}" for f in checking.run(books, a, live=True)["facts"] if f["points_to"] != "neutral"]
    return books.outside("\n".join(out))


class Folder:
    """CSV files in a folder: new ones, and ones that grow. A bad file is reported once and tried again when it changes."""

    def __init__(self, books, folder, **options):
        self.books, self.folder, self.options = books, Path(folder), options
        if not self.folder.is_dir():
            raise ValueError(f"there is no folder {folder}")
        self.before, self.done = {}, {}

    def look(self, say=print):
        """One look. A file is read once it has stopped changing between two looks. Returns the ids that got an alert."""
        ready = []
        for f in sorted(self.folder.glob("*.csv")):
            try:
                s = f.stat()
            except OSError:  # it was moved just now
                continue
            now = (s.st_size, s.st_mtime_ns)
            if self.before.get(f) == now != self.done.get(f):
                ready.append((f, now))
            self.before[f] = now
        for f, now in ready:
            try:
                rows, _, warnings = load_csv.payments(f, **self.options)
                n = self.books.add_payments(rows)["added"]
                say(f"{f.name}: {n:,} new payments")
                for w in warnings:
                    say(f"Note: {w}")
            except PermissionError:  # another program is still writing it
                continue
            except (ValueError, OSError) as e:
                say(f"{f.name} was not read: {re.sub(chr(10), ' ', str(e))}")
            self.done[f] = now
        return scan(self.books) if ready else []


def watch(books, folder, every=5, say=print, **options):
    box = Folder(books, folder, **options)
    say(f"Watching {box.folder.resolve()} for CSV files. Press Ctrl+C to stop.")
    found = scan(books)
    while True:
        if found:
            say(describe(books, found))
        time.sleep(every)
        found = box.look(say)
