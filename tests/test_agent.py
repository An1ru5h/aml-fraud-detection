import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import agent as G
import compare_versions
import investigator
import ledger as L

HEADER = ("Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,"
          "Amount Paid,Payment Currency,Payment Format,Is Laundering\n")
ROWS = [("08:00", "1,A", "2,B", 1000.00, 1), ("09:00", "2,B", "3,C", 990.00, 1), ("10:00", "4,D", "5,E", 7.00, 0)]


def pack(i, rank, a, b, time, paid):
    tx = {"id": f"T{i}", "time": f"2022-09-01 {time}", "from": a, "to": b, "paid": paid, "format": "ACH",
          "model_score": 0.9}
    return {"alert_id": f"T{i}", "transaction": tx, "features": {"hour": 8},
            "model": {"score": 0.9, "threshold": 0.5, "rank": rank, "out_of": 3},
            "before": {}, "during": {}, "after": {}}


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "t.csv").write_text(HEADER + "".join(
        f"2022/09/01 {t},{a},{b},{x},US Dollar,{x},US Dollar,ACH,{y}\n" for t, a, b, x, y in ROWS))
    L.build(tmp_path / "t.csv", tmp_path / "ledger.db")
    (tmp_path / "alerts.json").write_text(json.dumps([
        pack(0, 1, "1_A", "2_B", "08:00", "1,000.00 US Dollar"), pack(1, 2, "2_B", "3_C", "09:00", "990.00 US Dollar"),
        pack(2, 3, "4_D", "5_E", "10:00", "7.00 US Dollar")]))
    (tmp_path / "alert_labels.json").write_text(json.dumps({"T0": 1, "T1": 1, "T2": 0}))
    return tmp_path


def reply(content=None, calls=(), finish="stop"):
    message = {"content": content}
    if calls:
        message["tool_calls"] = [{"id": f"c{n}", "type": "function", "function": {"name": c, "arguments": a}}
                                 for n, (c, a) in enumerate(calls)]
    return {"choices": [{"message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10}}


def report(rec="escalate", ids=("T0",), summary="Paid 1,000.00 US Dollar."):
    return json.dumps({"summary": summary, "risk_level": "high", "recommendation": rec, "typologies": [],
                       "evidence": [{"finding": "f", "transaction_ids": list(ids)}], "mitigating_factors": [],
                       "next_steps": [], "narrative": "n"})


def error(code, body=b"{}", **headers):
    return urllib.error.HTTPError(G.GROQ_URL, code, "error", {k.replace("_", "-"): v for k, v in headers.items()},
                                  io.BytesIO(body))


def run(folder, replies, ids="T0", *more):
    """Runs main with scripted replies; returns the request bodies."""
    sent, replies = [], iter(replies)

    def post(url, body, headers):
        sent.append(json.loads(json.dumps(body)))
        r = next(replies)
        if isinstance(r, Exception):
            raise r
        return r

    G.main(["--ids", ids, "--limit", "5", "--alerts", str(folder / "alerts.json"), "--ledger", str(folder / "ledger.db"),
            "--out", str(folder / "b"), *more], post=post)
    return sent


def saved(folder, alert="T0"):
    return json.loads((folder / "b" / f"{alert}.json").read_text())


def test_looks_up_then_reports_from_what_it_found(folder):
    sent = run(folder, [
        reply(calls=[("related_alerts", "{}"), ("trace_money", '{"transaction_id": "T0", "direction": "forward"}')]),
        reply("B passed it on."), reply(report(ids=["T0", "T1"]))])
    case = saved(folder)
    assert [c["name"] for c in case["lookups"]] == ["related_alerts", "trace_money"]
    assert "2 alerts in the group" in case["lookups"][0]["result"] and "T1" in case["lookups"][1]["result"]
    assert case["unknown_ids"] == [] and case["notes"] == "B passed it on." and case["usage"]["input_tokens"] == 300
    assert [m["role"] for m in sent[1]["messages"]] == ["system", "user", "assistant", "tool", "tool"]
    assert "tools" not in sent[2] and sent[2]["response_format"]["json_schema"]["strict"]
    assert "WHAT YOU FOUND" in sent[2]["messages"][1]["content"] and "B passed it on." in sent[2]["messages"][1]["content"]
    # Same base instructions and evidence as version A; no labels anywhere.
    assert all(b["messages"][0]["content"].startswith(investigator.SYSTEM) for b in sent)
    assert "Is Laundering" not in json.dumps(sent) and "label" not in json.dumps(sent).lower()


def test_lookup_limit_is_kept(folder):
    many = [("account_summary", json.dumps({"account": a})) for a in ("1_A", "2_B", "3_C", "4_D")]
    sent = run(folder, [reply(calls=many[:1]), reply(calls=many[1:]), reply(report())], "T0", "--max-lookups", "3")
    assert len(saved(folder)["lookups"]) == 3 and len(sent) == 3


def test_bad_lookups_become_messages_not_crashes(folder):
    calls = [("account_summary", '{"account": "nobody"}'), ("account_summary", "not json"), ("delete_all", "{}"),
             ("trace_money", "{}"), ("related_alerts", "{}"), ("related_alerts", "{}")]
    run(folder, [reply(calls=calls), reply(report())])
    r = [c["result"] for c in saved(folder)["lookups"]]
    assert all(x.startswith("Error") for x in r[:4]) and r[5] == "You already made this lookup."


def test_self_check_gets_one_fix(folder):
    bad = report(ids=["T0", "T77"], summary="Paid 1,234.56 US Dollar.")
    sent = run(folder, [reply("ok"), reply(bad), reply(report())])
    c = saved(folder)
    assert c["self_check"]["first"] == {"rounded_amounts": [], "unknown_ids": ["T77"], "unknown_amounts": ["1,234.56"]}
    assert not any(c["self_check"]["final"].values()) and "T77" in sent[2]["messages"][1]["content"]
    # A fix that is no better is not used, and what is still wrong is recorded.
    run(folder, [reply("ok"), reply(report(ids=["T77"])), reply(report("close", ids=["T88"]))], "T1")
    c = saved(folder, "T1")
    assert c["report"]["recommendation"] == "escalate" and c["unknown_ids"] == ["T77"]


def test_rounded_amounts_are_sent_back(folder):
    sent = run(folder, [reply("ok"), reply(report(summary="It took in $190 k, then \u20ac67.99\u202fM left.")), reply(report())])
    assert saved(folder)["self_check"]["first"]["rounded_amounts"] == ["$190 k", "\u20ac67.99\u202fM"]
    assert "These are rounded: $190 k" in sent[2]["messages"][1]["content"]
    fine = json.loads(report(summary="Paid 1,000.00 US Dollar in 24 hours, 13 minutes after T0."))
    assert G.problems(fine, "T0 1,000.00")["rounded_amounts"] == []


def test_summary_separates_the_day_before_from_the_whole_period(folder):
    run(folder, [reply(calls=[("account_summary", '{"account": "2_B"}')]), reply("ok"), reply(report(ids=["T1"]))], "T1")
    lines = saved(folder, "T1")["lookups"][0]["result"].split("\n")
    assert "paid in 1 transactions from 1 other accounts, total 1,000.00 US Dollar" in lines[1]
    assert "paid out 0 transactions" in lines[1]  # the alert itself is not before the alert
    assert lines[2].startswith("EVERYTHING BELOW IS THE WHOLE PERIOD") and "PAID OUT: 1" in "\n".join(lines[3:])


def test_quota_stops_and_the_next_run_carries_on(folder):
    run(folder, [reply(calls=[("related_alerts", "{}")]), error(429, Retry_After="3000")], "T0,T1")
    assert not (folder / "b" / "T0.json").exists()
    sent = run(folder, [reply("enough"), reply(report())])
    assert len(sent) == 2 and sent[0]["messages"][-1]["role"] == "tool"  # the first lookup was not repeated
    assert len(saved(folder)["lookups"]) == 1
    assert run(folder, []) == []  # finished cases are skipped


def test_bad_format_is_retried_and_big_request_is_shortened(folder):
    run(folder, [error(400, b'{"error":{"code":"tool_use_failed"}}'), reply("ok"), error(413), reply(report())])
    assert saved(folder)["report"]["recommendation"] == "escalate"


def test_refused_request_shows_the_reason_and_stops(folder, capsys):
    sent = run(folder, [error(403, b'{"error":{"message":"Access denied"}}')], "T0,T1")
    assert len(sent) == 1 and "Groq error 403" in (out := capsys.readouterr().out) and "Access denied" in out


def test_cut_off_report_is_not_saved_but_lookups_are(folder):
    run(folder, [reply("ok"), reply(report(), finish="length")])
    assert not (folder / "b" / "T0.json").exists()
    assert len(run(folder, [reply(report())])) == 1  # goes straight to the report


def test_fit_keeps_whole_lines():
    long = "\n".join(f"T{i} | 1,000.00" for i in range(200))
    out = G.fit([long, "short"], 500)
    assert sum(map(len, out)) <= 500 and out[1] == "short"
    assert all(l in long.split("\n") or l == "(cut to save space)" for l in out[0].split("\n"))


def test_compare_versions(folder, capsys):
    a = folder / "a"
    a.mkdir()
    for i, rec in (("T0", "needs_more_information"), ("T2", "escalate")):
        (a / f"{i}.json").write_text(json.dumps({"alert_id": i, "model": "openai/gpt-oss-120b", "report": json.loads(
            report(rec, ids=[i], summary="s")), "usage": {"input_tokens": 1, "output_tokens": 1}}))
    run(folder, [reply("ok"), reply(report()), reply("ok"), reply(report("close", ids=["T2"], summary="s"))], "T0,T2")
    compare_versions.main(["--a", str(a), "--b", str(folder / "b"), "--reports", str(folder)])
    r = json.loads((folder / "compare_versions.json").read_text())
    assert (r["A"]["clear_and_right"], r["A"]["clear_and_wrong"], r["A"]["undecided"]) == (0, 1, 1)
    assert (r["B"]["clear_and_right"], r["B"]["clear_and_wrong"], r["B"]["undecided"]) == (2, 0, 0)
    assert "T2 (false alarm): escalate -> close" in capsys.readouterr().out
