"""Runs the small checks in checks/. Each one looks at a case and states facts, worked out by code, with the payments that show them.

To add your own, copy a file in checks/, or point AML_CHECKS at a folder of yours. See CONTRIBUTING.md.
"""
import importlib.util
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import List

from ledger import ROOT, TIME

FOLDER = ROOT / "checks"
POINTS = ("suspicious", "ordinary", "neutral")
MOST = 2000  # payments read per account


@dataclass(frozen=True)
class Payment:
    id: str
    time: datetime
    sender: str
    receiver: str
    amount: float
    currency: str
    received: float
    received_currency: str
    type: str
    has_alert: bool


@dataclass
class Fact:
    text: str                 # one plain sentence, with exact amounts
    payments: List[str]       # ids of the payments that show it
    points: str = "neutral"   # suspicious, ordinary (an innocent explanation) or neutral
    check: str = field(default="", compare=False)


class Case:
    """What a check can use: the alert, and any account's payments up to 7 days before and after it. With live=True there is
    no "after": only what was known in the alert's own minute."""

    def __init__(self, books, alert_id, days=7, live=False):
        self.books, self.days, self.live = books, days, live
        self._names = {}
        with books._open() as con:
            row = books._row(con, alert_id)
            self._alerts = {r["id"] for r in con.execute("SELECT id FROM alert")}
            self.alert = self._payment(con, row)
        self._seen = {}

    def _payment(self, con, r):
        def name(i):
            if i not in self._names:
                self._names[i] = con.execute("SELECT name FROM account WHERE id = ?", (i,)).fetchone()[0]
            return self._names[i]
        return Payment(f"T{r['id']}", self.books.base + timedelta(minutes=r["t"]), name(r["sender"]), name(r["receiver"]), r["paid"],
                       r["paid_currency"], r["received"], r["received_currency"], r["format"], r["id"] in self._alerts)

    def payments(self, account):
        """An account's payments, oldest first."""
        if account not in self._seen:
            t = int((self.alert.time - self.books.base).total_seconds() // 60)
            with self.books._open() as con:
                a = self.books._account(con, account)
                rows = con.execute("SELECT * FROM (SELECT * FROM tx WHERE (sender = ? OR receiver = ?) AND t BETWEEN ? AND ? "
                                   "ORDER BY ABS(t - ?), id LIMIT ?) ORDER BY t, id",
                                   (a, a, t - self.days * 1440, t + (0 if self.live else self.days * 1440), t, MOST)).fetchall()
                self._seen[account] = [self._payment(con, r) for r in rows]
        return self._seen[account]

    def money_in(self, account):
        return [p for p in self.payments(account) if p.receiver == account != p.sender]

    def money_out(self, account):
        return [p for p in self.payments(account) if p.sender == account != p.receiver]


def money(amount, currency):
    return f"{amount:,.2f} {currency}"


def gap(a, b):
    minutes = int((b - a).total_seconds() // 60)
    if minutes < 120:
        return "in the same minute" if minutes == 0 else f"{minutes} minute{'' if minutes == 1 else 's'} later"
    return f"{minutes // 60} hours {minutes % 60} minutes later"


def when(t):
    return t.strftime(TIME)


def load(folders=None):
    """Every check as (name, function). A file is a check if it has a function called check."""
    folders = folders or [FOLDER, *filter(None, [os.environ.get("AML_CHECKS")])]
    found = []
    for folder in folders:
        for file in sorted(Path(folder).glob("*.py")):
            if file.name.startswith("_"):
                continue
            spec = importlib.util.spec_from_file_location(f"aml_check_{file.stem}", file)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            if callable(getattr(module, "check", None)):
                found.append((file.stem, module.check))
    return found


def run(books, alert_id, checks=None, live=False):
    """All facts about an alert, and which checks failed. One broken check never stops the others."""
    case, facts, failed = Case(books, alert_id, live=live), [], []
    for name, check in load() if checks is None else checks:
        try:
            for f in check(case) or []:
                if f.points not in POINTS or not f.payments:
                    raise ValueError("a fact needs payments, and points must be suspicious, ordinary or neutral")
                f.check = name
                facts.append(f)
        except Exception as e:
            failed.append({"check": name, "error": f"{type(e).__name__}: {e}"})
    return {"facts": [{"check": f.check, "points_to": f.points, "fact": f.text, "payments": f.payments} for f in facts], "failed": failed}
