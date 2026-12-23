"""MCP server: lets Claude or another AI app investigate the alerts.

Set up:  python src/ledger.py data/HI-Small_Trans.csv     (once)
Run:     python src/mcp_server.py                          (the AI app normally starts it)

Every tool only reads. There is no tool to approve, reject or close a case: a person does
that in the review screen. The true labels cannot be reached from here.
"""
import json
import os
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from groups import HOURS, group_alerts
from ledger import DB, ROOT, Ledger

ALERTS = Path(os.environ.get("AML_ALERTS", ROOT / "reports" / "alerts.json"))
LEDGER = Path(os.environ.get("AML_LEDGER", DB))

server = MCPServer("aml-investigator", instructions="""\
Tools for investigating money-laundering alerts in IBM's synthetic data. Start with list_alerts, \
then get_evidence. Use trace_money and account_summary to test an idea, and look for innocent \
explanations as hard as for guilty ones. Times are only to the minute, so never claim an order \
between transactions in the same minute. A model score is a lead, not proof, and the model gives \
no reasons, so never say what drove a score. When you describe where an account's money comes from \
or goes, cover its largest payments as well as its regular ones. Use related_alerts to see whether \
the alert is part of something bigger. Before giving a report, run check_report on its text and \
fix what it finds; it checks ids and amounts, not reasoning, so also check that each claim follows \
from the evidence. You can recommend, but only a person can decide a case.""")
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)


@lru_cache(maxsize=1)
def ledger():
    return Ledger(LEDGER)


@lru_cache(maxsize=1)
def alerts():
    if not ALERTS.exists():
        raise FileNotFoundError(f"{ALERTS} is missing. Run: python src/alerts.py data/HI-Small_Trans.csv")
    return {p["alert_id"]: p for p in json.loads(ALERTS.read_text())}


@lru_cache(maxsize=8)
def groups(hours):
    return group_alerts(list(alerts().values()), hours)


@server.tool(annotations=READ_ONLY)
def list_alerts(limit: int = 10, skip: int = 0) -> dict:
    """List the model's alerts, highest score first."""
    packs = list(alerts().values())
    page = packs[max(0, skip):max(0, skip) + max(1, min(limit, 50))]
    return {"total": len(packs), "alerts": [{"rank": p["model"]["rank"], **p["transaction"]} for p in page]}


@server.tool(annotations=READ_ONLY)
def get_evidence(alert_id: str) -> dict:
    """Get an alert's evidence: the transaction, the model's score and features, and both
    accounts' transactions in the 24 hours before, in the same minute and in the 24 hours after."""
    if alert_id not in alerts():
        raise ValueError(f"no alert '{alert_id}'. Use list_alerts to see them")
    return alerts()[alert_id]


@server.tool(annotations=READ_ONLY)
def related_alerts(alert_id: str, hours: int = HOURS) -> dict:
    """Find alerts linked to this one: each shares an account with another in the group, at most
    `hours` apart. Also lists the accounts that appear most. A group is a lead, not proof."""
    get_evidence(alert_id)  # gives a clear error for an unknown id
    group = next(g for g in groups(hours) if alert_id in g)
    packs = [alerts()[a] for a in group]
    seen = Counter(a for p in packs for a in {p["transaction"]["from"], p["transaction"]["to"]})
    return {"alert_id": alert_id, "alerts_in_group": len(group),
            "accounts_in_most_alerts": [{"account": a, "alerts": n} for a, n in seen.most_common(5) if n > 1],
            "alerts": [p["transaction"] for p in packs]}


@server.tool(annotations=READ_ONLY)
def account_activity(account: str, start: Optional[str] = None, end: Optional[str] = None,
                     direction: Literal["out", "in", "both"] = "both", limit: int = 30) -> dict:
    """List an account's transactions, oldest first (at most 100). Accounts are written
    bank_account; times like 2022-09-09 08:30."""
    return ledger().activity(account, start, end, direction, limit)


@server.tool(annotations=READ_ONLY)
def account_summary(account: str, start: Optional[str] = None, end: Optional[str] = None) -> dict:
    """Summarise who an account pays and is paid by: totals per currency, regular payers and
    payees, the largest payments, and how many payers have paid no one else. Many different
    accounts on one side can mean fan-in or fan-out, or just a business."""
    return ledger().summary(account, start, end)


@server.tool(annotations=READ_ONLY)
def trace_money(transaction_id: str, direction: Literal["forward", "backward"] = "forward",
                hours: int = 24, hops: int = 3, branch: int = 4) -> dict:
    """Follow money on from a transaction, or back to where it may have come from. hours is the
    longest wait at each account (up to 168), hops the number of steps (up to 5) and branch the
    closest-matching payments kept at each step (up to 8)."""
    return ledger().trace(transaction_id, direction, hours, hops, branch)


@server.tool(annotations=READ_ONLY)
def check_report(text: str) -> dict:
    """Check that every transaction id and amount in a draft report is real. Run this before
    giving the report to a person."""
    return ledger().check_claims(text)


if __name__ == "__main__":
    server.run()
