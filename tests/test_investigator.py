import io
import json
import sys
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from alerts import Evidence
from data import load
from features import build
from make_sample import make
import investigator


@pytest.fixture(scope="module")
def packs(tmp_path_factory):
    path = tmp_path_factory.mktemp("i") / "s.csv"
    make(path, n=4000, chains=30)
    df = load(path)
    scores = np.random.default_rng(0).random(len(df))
    ev = Evidence(df, build(df), scores)
    laundering = np.flatnonzero(df["is_laundering"].to_numpy() == 1)[:5]
    return df, [ev.pack(i, rank + 1, len(df), 0.5) for rank, i in enumerate(laundering)]


class FakeClient:
    """Stands in for anthropic.Anthropic and returns a fixed report."""

    def __init__(self, report, stop_reason="end_turn"):
        self.calls = []
        text = json.dumps(report)

        def create(**kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(
                stop_reason=stop_reason, model=kwargs["model"],
                content=[SimpleNamespace(type="text", text=text)],
                usage=SimpleNamespace(input_tokens=1000, output_tokens=200, cache_read_input_tokens=0))

        self.beta = SimpleNamespace(messages=SimpleNamespace(create=create))


def report_citing(ids):
    return {"summary": "s", "risk_level": "high", "recommendation": "escalate",
            "typologies": ["fan-out"], "evidence": [{"finding": "f", "transaction_ids": ids}],
            "mitigating_factors": [], "next_steps": ["check"], "narrative": "n"}


def test_evidence_never_includes_the_label(packs):
    df, ps = packs
    text = json.dumps(ps) + "".join(investigator.render(p) for p in ps)
    assert "launder" not in text.lower()


def test_before_window_is_the_24_hours_before(packs):
    df, ps = packs
    for p in ps:
        t = df["timestamp"].iloc[int(p["alert_id"][1:])]
        for g in p["before"].values():
            for tx in g["shown"]:
                ts = df["timestamp"].iloc[int(tx["id"][1:])]
                assert t - np.timedelta64(1, "D") <= ts < t.floor("min")
        for g in p["after"].values():
            for tx in g["shown"]:
                ts = df["timestamp"].iloc[int(tx["id"][1:])]
                assert t < ts <= t + np.timedelta64(1, "D")


def test_report_is_saved_and_unknown_ids_are_flagged(packs, tmp_path):
    _, ps = packs
    alerts = tmp_path / "alerts.json"
    alerts.write_text(json.dumps(ps))
    real = ps[0]["alert_id"]
    client = FakeClient(report_citing([real, "T99999999"]))
    args = ["--provider", "claude", "--alerts", str(alerts), "--out", str(tmp_path / "cases"), "--limit", "2"]
    investigator.main(args, client)

    case = json.loads((tmp_path / "cases" / f"{real}.json").read_text())
    assert case["status"] == "pending_review"
    assert case["unknown_ids"] == ["T99999999"]
    assert len(client.calls) == 2
    # Already drafted alerts are not paid for twice.
    investigator.main(args, client)
    assert len(client.calls) == 4  # the next two alerts, not the first two again
    assert len(list((tmp_path / "cases").glob("*.json"))) == 4


def test_refusal_is_not_saved(packs, tmp_path):
    _, ps = packs
    alerts = tmp_path / "alerts.json"
    alerts.write_text(json.dumps(ps[:1]))
    client = FakeClient(report_citing([]), stop_reason="refusal")
    investigator.main(["--provider", "claude", "--alerts", str(alerts), "--out", str(tmp_path / "cases")], client)
    assert not list((tmp_path / "cases").glob("*.json"))


def gemini_reply(report, status="completed"):
    return {"model": "gemini-4-hydrogen", "status": status,
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": json.dumps(report)}]}],
            "usage": {"total_input_tokens": 1000, "total_output_tokens": 200, "total_thought_tokens": 50}}


def http_error(code, retry_after=None):
    return urllib.error.HTTPError(investigator.GEMINI_URL, code, "error",
                                  {"Retry-After": retry_after} if retry_after else {}, io.BytesIO(b"{}"))


def run_gemini(ps, tmp_path, post, limit=5):
    alerts = tmp_path / "alerts.json"
    alerts.write_text(json.dumps(ps))
    investigator.main(["--alerts", str(alerts), "--out", str(tmp_path / "cases"),
                       "--limit", str(limit), "--pause", "0"], post=post)
    return sorted(p.stem for p in (tmp_path / "cases").glob("*.json"))


def test_gemini_report_is_saved(packs, tmp_path):
    _, ps = packs
    sent = []

    def post(url, body, headers):
        sent.append(body)
        return gemini_reply(report_citing([ps[0]["alert_id"]]))

    saved = run_gemini(ps[:2], tmp_path, post)
    assert saved == sorted(p["alert_id"] for p in ps[:2])
    assert sent[0]["response_format"]["schema"] == investigator.SCHEMA
    assert sent[0]["store"] is False
    case = json.loads((tmp_path / "cases" / f"{ps[0]['alert_id']}.json").read_text())
    assert case["unknown_ids"] == [] and case["usage"]["output_tokens"] == 250


def test_gemini_waits_after_rate_limit(packs, tmp_path):
    _, ps = packs
    replies = [http_error(429, retry_after="0"), gemini_reply(report_citing([]))]

    def post(url, body, headers):
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    assert run_gemini(ps[:1], tmp_path, post) == [ps[0]["alert_id"]]


def test_gemini_bad_reply_is_not_saved(packs, tmp_path):
    _, ps = packs
    bad = gemini_reply({"summary": "missing fields"})
    assert run_gemini(ps[:1], tmp_path, lambda *a: bad) == []
    unfinished = gemini_reply(report_citing([]), status="incomplete")
    assert run_gemini(ps[:1], tmp_path, lambda *a: unfinished) == []


def test_gemini_retries_once_after_no_reply(packs, tmp_path):
    _, ps = packs
    replies = [TimeoutError("The read operation timed out"), gemini_reply(report_citing([]))]

    def post(url, body, headers):
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    assert run_gemini(ps[:1], tmp_path, post) == [ps[0]["alert_id"]]


def test_gemini_stops_when_nothing_replies(packs, tmp_path):
    _, ps = packs
    calls = []

    def post(url, body, headers):
        calls.append(1)
        raise TimeoutError("The read operation timed out")

    assert run_gemini(ps, tmp_path, post) == []  # 5 alerts waiting
    assert len(calls) == 4  # two alerts, each tried twice, then it stops


def test_gemini_bad_key_stops_at_once(packs, tmp_path):
    _, ps = packs
    calls = []

    def post(url, body, headers):
        calls.append(1)
        raise http_error(403)

    assert run_gemini(ps, tmp_path, post) == []
    assert len(calls) == 1
