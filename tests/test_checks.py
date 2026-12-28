import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "tests")]
import checking
import own_ai
from books import Books
from checking import Fact
from test_agent import error, reply, report
from test_own_data import example, pay, post, ring  # noqa: F401


def facts(books, ref):
    r = checking.run(books, books.inside(ref))
    assert r["failed"] == []
    return {(f["check"], f["points_to"]): f for f in books.outside(r)["facts"]}


def small(tmp_path, payments, alert):
    b = Books(tmp_path / "b.db", create=True)
    b.add_payments(payments)
    b.add_alerts([{"payment_id": alert}])
    return b


def test_example_ring_and_payroll(example):  # noqa: F811
    f = facts(example, "PAY-1292")
    assert "2 hours 35 minutes after the last came in" in f["passed_on", "suspicious"]["fact"] or "5 hours" in f["passed_on", "suspicious"]["fact"]
    assert "Sender 1 to Lakeside Trading to Northgate Imports to Sender 1" in f["came_back", "suspicious"]["fact"]
    assert f["came_back", "suspicious"]["payments"] == ["PAY-1272", "PAY-1292", "PAY-1301"]
    assert "all just under 10,000" in f["just_under_limit", "suspicious"]["fact"]
    payroll = facts(example, "PAY-1106")
    assert ("usual_payment", "ordinary") in payroll and not any(p == "suspicious" for _, p in payroll)


def test_money_that_left_first_did_not_come_back(tmp_path):
    b = small(tmp_path, [pay("P1", "2026-01-01T10:00", "A", "B"), pay("P2", "2026-01-01T09:00", "B", "C"), pay("P3", "2026-01-01T11:00", "C", "A")], "P1")
    assert not any(c == "came_back" for c, _ in facts(b, "P1"))


def test_same_minute_has_no_order(tmp_path):
    b = small(tmp_path, [pay("P1", "2026-01-01T10:00", "A", "B"), pay("P2", "2026-01-01T10:00", "B", "A")], "P1")
    f = facts(b, "P1")
    assert not any(c == "came_back" for c, _ in f) and "which came first is unknown" in f["passed_on", "suspicious"]["fact"]


def test_two_near_the_limit_is_not_a_pattern(tmp_path):
    b = small(tmp_path, [pay("P1", "2026-01-01T10:00", "A", "B", 9500), pay("P2", "2026-01-01T11:00", "C", "B", 9600), pay("P3", "2026-01-01T12:00", "D", "B", 10000)], "P1")
    assert not any(c == "just_under_limit" for c, _ in facts(b, "P1"))


def test_regular_payment_is_an_innocent_sign(tmp_path):
    b = small(tmp_path, [pay(f"P{d}", f"2026-01-0{d}T10:00", "Tenant", "Landlord", 500) for d in (1, 3, 5)], "P5")
    assert "2 time(s)" in facts(b, "P5")["usual_payment", "ordinary"]["fact"]


def test_a_broken_check_does_not_stop_the_rest(example):  # noqa: F811
    def broken(case):
        raise RuntimeError("oops")
    fine = lambda case: [Fact("Fine.", [case.alert.id])]
    r = checking.run(example, ring(example), [("broken", broken), ("empty", lambda c: [Fact("No proof.", [])]), ("fine", fine)])
    assert [f["check"] for f in r["facts"]] == ["fine"] and [f["check"] for f in r["failed"]] == ["broken", "empty"]


def test_your_own_folder_of_checks_is_used(example, tmp_path, monkeypatch):  # noqa: F811
    (tmp_path / "mine.py").write_text("from checking import Fact\ndef check(case):\n    return [Fact('Mine ran.', [case.alert.id], 'ordinary')]\n")
    (tmp_path / "_notes.py").write_text("raise RuntimeError('must not be loaded')\n")
    monkeypatch.setenv("AML_CHECKS", str(tmp_path))
    assert any(f["check"] == "mine" for f in checking.run(example, ring(example))["facts"])


def test_every_check_explains_itself():
    for file in checking.FOLDER.glob("[!_]*.py"):
        assert file.read_text().startswith('"""'), f"{file.name} needs a first line that says what it looks for"


# ---------- the second look ----------
def problems(*p):
    return reply(json.dumps({"problems": [{"claim": c, "why": w} for c, w in p]}))


def scripted(replies, sent):
    replies = iter(replies)

    def send(url, body, headers):
        sent.append(json.dumps(body))
        r = next(replies)
        if isinstance(r, Exception):
            raise r
        return r
    return send


def test_review_corrects_a_wrong_claim(example, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AML_AI_KEY", "k")
    a, sent = ring(example), []
    own_ai.investigate(example, a, scripted([reply("ok"), reply(report(ids=(a,), summary="Moved on within minutes.")), problems(("within minutes", "it took 2 hours 35 minutes")),
                                             reply(report(ids=(a,), summary="Moved on after 2 hours 35 minutes."))], sent))
    r = json.loads(example.job(a)["result"])
    assert r["report"]["summary"] == "Moved on after 2 hours 35 minutes." and r["review"]["rewritten"] and r["review"]["problems"]
    assert "2 hours 35 minutes" in sent[0] and "FACTS WORKED OUT BY CODE" in sent[2] and "within minutes" in sent[3]


def test_review_never_swaps_in_a_report_with_made_up_ids(example, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AML_AI_KEY", "k")
    a = ring(example)
    own_ai.investigate(example, a, scripted([reply("ok"), reply(report(ids=(a,), summary="Fine.")), problems(("x", "y")), reply(report(ids=("T99999",), summary="Worse."))], []))
    r = json.loads(example.job(a)["result"])
    assert r["report"]["summary"] == "Fine." and not r["review"]["rewritten"] and r["review"]["problems"]


def test_limit_during_review_does_not_repeat_the_investigation(example, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AML_AI_KEY", "k")
    a, sent = ring(example), []
    own_ai.investigate(example, a, scripted([reply("ok"), reply(report(ids=(a,), summary="Fine.")), error(429, Retry_After="3000")], []))
    assert example.job(a)["state"] == "waiting"
    own_ai.investigate(example, a, scripted([problems()], sent))
    assert example.job(a)["state"] == "done" and len(sent) == 1


def test_unusable_review_keeps_the_report(example, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AML_AI_KEY", "k")
    a = ring(example)
    own_ai.investigate(example, a, scripted([reply("ok"), reply(report(ids=(a,), summary="Fine.")), reply("not json")], []))
    assert json.loads(example.job(a)["result"])["review"]["done"] is False


def test_commands_without_a_server(example, monkeypatch, capsys):  # noqa: F811
    import aml
    monkeypatch.setenv("AML_AI_KEY", "k")
    base = ["--books", str(example.db)]
    aml.main([*base, "checks", "PAY-1292"])
    assert "[suspicious] Money went Sender 1" in capsys.readouterr().out
    a, calls = ring(example), []
    monkeypatch.setattr(own_ai, "_post_json", scripted([reply("ok"), reply(report(ids=(a,), summary=f"About {a}.")), problems(("c", "w")), reply(report(ids=(a,), summary="Fixed."))], calls))
    aml.main([*base, "investigate", "PAY-1292"])
    out = capsys.readouterr().out
    assert "Fixed." in out and "1 problem(s) found; the report was rewritten" in out and "PAY-1292" in out
    aml.main([*base, "investigate", "PAY-1292"])  # the finished report is shown again without asking the AI
    assert "Fixed." in capsys.readouterr().out and len(calls) == 4


def test_the_example_in_the_guide_works(example, tmp_path, monkeypatch):  # noqa: F811
    code = (ROOT / "CONTRIBUTING.md").read_text().split("```python\n")[1].split("```")[0]
    (tmp_path / "night_payment.py").write_text(code)
    monkeypatch.setenv("AML_CHECKS", str(tmp_path))
    assert checking.run(example, ring(example))["failed"] == []
    b = small(tmp_path, [pay("P1", "2026-01-01T03:15", "A", "B")], "P1")
    assert any("03:15" in f["fact"] for f in checking.run(b, b.inside("P1"))["facts"])


def test_other_users_of_the_agent_keep_their_wording(example, monkeypatch):  # noqa: F811
    import agent
    from investigator import SYSTEM, render
    monkeypatch.setenv("AML_AI_KEY", "k")
    for replies in ([error(401)], [reply("ok"), reply(report(ids=(ring(example),), summary="Fine.")), problems()]):
        own_ai.investigate(example, ring(example), scripted(replies, []))
        assert agent.SYSTEM is SYSTEM and agent.render is render
