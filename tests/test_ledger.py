import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import ledger as L
from groups import group_alerts

HEADER = ("Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,"
          "Amount Paid,Payment Currency,Payment Format,Is Laundering\n")
ROWS = [  # A pays B, B converts to euros and pays C in the same minute, C pays A back; D is ordinary
    ("2022/09/01 08:00", "1", "A", "2", "B", 1000.00, "US Dollar", 1000.00, "US Dollar", 1),  # T0
    ("2022/09/01 09:00", "2", "B", "2", "B", 900.50, "Euro", 1000.00, "US Dollar", 1),        # T1
    ("2022/09/01 09:00", "2", "B", "3", "C", 900.50, "Euro", 900.50, "Euro", 1),              # T2
    ("2022/09/01 12:00", "3", "C", "1", "A", 890.00, "Euro", 890.00, "Euro", 1),              # T3
    ("2022/09/01 13:00", "4", "D", "2", "B", 5.25, "US Dollar", 5.25, "US Dollar", 0),        # T4
    ("2022/09/03 09:00", "2", "B", "4", "D", 1000.00, "US Dollar", 1000.00, "US Dollar", 0),  # T5
]


@pytest.fixture(scope="module")
def paths(tmp_path_factory):
    d = tmp_path_factory.mktemp("with space")
    csv = d / "t.csv"
    csv.write_text(HEADER + "".join(",".join(map(str, (*r[:9], "ACH", r[9]))) + "\n" for r in ROWS))
    L.build(csv, d / "ledger.db")
    return d


@pytest.fixture(scope="module")
def led(paths):
    return L.Ledger(paths / "ledger.db")


def test_labels_are_not_in_the_ledger(paths):
    con = sqlite3.connect(paths / "ledger.db")
    schema = " ".join(r[0] for r in con.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"))
    con.close()
    assert "launder" not in schema.lower() and "label" not in schema.lower()


def test_ledger_is_read_only(led):
    with led._open() as con, pytest.raises(sqlite3.OperationalError):
        con.execute("DELETE FROM tx")


def test_activity_and_summary(led):
    a = led.activity("2_B", direction="out")
    assert [x["id"] for x in a["shown"]] == ["T1", "T2", "T5"] and a["total"] == 3
    assert led.activity("2_B", end="2022-09-01 09:00", limit=1) ["total"] == 3
    s = led.summary("2_B")
    assert s["paid_in"]["different_accounts"] == 2 and s["payments_to_itself"] == 1
    assert s["paid_in"]["totals"] == ["1,005.25 US Dollar"]
    assert [x["id"] for x in s["paid_in"]["largest"]] == ["T0", "T4"]
    assert s["paid_in"]["payers_who_paid_no_one_else"] == 2  # A and D only ever pay B
    assert led.summary("4_D")["paid_in"]["payers_who_paid_no_one_else"] == 0  # B also pays C
    empty = led.summary("4_D", end="2022-09-01 08:30")
    assert empty["paid_in"]["transactions"] == 0 and empty["paid_in"]["largest"] == []


def alert(i, time, a, b, score=0.9):
    return {"alert_id": f"T{i}", "transaction": {"id": f"T{i}", "time": time, "from": a, "to": b},
            "model": {"rank": i, "score": score}}


def test_group_alerts():
    packs = [alert(1, "2022-09-01 08:00", "A", "HUB"), alert(2, "2022-09-01 20:00", "B", "HUB"),
             alert(3, "2022-09-02 19:00", "HUB", "C"),        # 23 hours after T2: joined through T2
             alert(4, "2022-09-05 08:00", "D", "HUB", 0.99),  # same account but days later
             alert(5, "2022-09-01 08:00", "X", "Y", 0.8)]
    assert group_alerts(packs) == [["T4"], ["T1", "T2", "T3"], ["T5"]]
    assert group_alerts(packs, hours=1) == [["T4"], ["T1"], ["T2"], ["T3"], ["T5"]]
    assert group_alerts([]) == []
    with pytest.raises(ValueError):
        group_alerts(packs, hours=0)


def test_trace_forward_finds_the_loop(led):
    t = led.trace("T0", hours=24, hops=4)
    by_id = {x["id"]: x for x in t["links"]}
    assert list(by_id) == ["T1", "T2", "T3"]  # T5 is outside 24 hours
    assert by_id["T1"]["similar_amount"] and by_id["T3"]["back_to_start"]
    assert led.trace("T1", hops=1)["links"][0]["order"] == "same minute, order unknown"


def test_trace_backward(led):
    ids = [x["id"] for x in led.trace("T3", "backward", hops=3)["links"]]
    assert ids[0] == "T2" and "T0" in ids and "T4" not in ids


def test_check_claims(led):
    good = led.check_claims("In T0, 1,000.00 US Dollar was paid; T2 sent 900.50 Euro.")
    assert good["ok"]
    bad = led.check_claims("T0 paid 1,234.56 US Dollar, then T999 followed.")
    assert not bad["ok"] and bad["ids_that_do_not_exist"] == ["T999"]
    assert bad["amounts_not_in_cited_transactions"] == ["1,234.56"]
    assert not led.check_claims("Looks suspicious.")["ok"]


@pytest.mark.parametrize("call", [
    lambda l: l.transaction("T99"), lambda l: l.transaction("0; DROP TABLE tx"),
    lambda l: l.activity("nobody"), lambda l: l.activity("1_A", start="yesterday"), lambda l: l.trace("T0", "up")])
def test_bad_input_gives_a_clear_error(led, call):
    with pytest.raises(ValueError):
        call(led)


def test_server_over_mcp(paths, monkeypatch):
    pytest.importorskip("mcp.server.mcpserver")
    from mcp import Client
    import mcp_server as S
    (paths / "alerts.json").write_text(json.dumps([
        alert(0, "2022-09-01 08:00", "1_A", "2_B"), alert(2, "2022-09-01 09:00", "2_B", "3_C")]))
    monkeypatch.setattr(S, "ALERTS", paths / "alerts.json")
    monkeypatch.setattr(S, "LEDGER", paths / "ledger.db")
    S.alerts.cache_clear(), S.ledger.cache_clear(), S.groups.cache_clear()

    async def go():
        async with Client(S.server) as c:
            tools = (await c.list_tools()).tools
            assert {t.name for t in tools} == {"list_alerts", "get_evidence", "related_alerts", "account_activity",
                                               "account_summary", "trace_money", "check_report"}
            assert all(t.annotations.read_only_hint for t in tools)
            ok = await c.call_tool("trace_money", {"transaction_id": "T0"})
            assert not ok.is_error and "T1" in ok.content[0].text
            related = json.loads((await c.call_tool("related_alerts", {"alert_id": "T0"})).content[0].text)
            assert related["alerts_in_group"] == 2
            assert related["accounts_in_most_alerts"] == [{"account": "2_B", "alerts": 2}]
            for tool in ("get_evidence", "related_alerts"):
                assert (await c.call_tool(tool, {"alert_id": "T5"})).is_error
    asyncio.run(go())
    S.alerts.cache_clear(), S.ledger.cache_clear(), S.groups.cache_clear()
