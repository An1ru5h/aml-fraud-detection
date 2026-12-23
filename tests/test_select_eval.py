import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import investigator
from select_eval import select
from test_investigator import FakeClient, packs, report_citing  # noqa: F401  (fixture)


def fake_alerts(n=90):
    packs = [{"alert_id": f"T{i}", "model": {"rank": i + 1, "score": 1 - i / n}} for i in range(n)]
    labels = {p["alert_id"]: int(i % 3 != 0) for i, p in enumerate(packs)}  # a third are false alarms
    return packs, labels


def test_every_band_gets_both_kinds():
    packs, labels = fake_alerts()
    rows = select(packs, labels, {"laundering": 4, "false_alarm": 3}, always=["T1"])
    assert "T1" in [r["alert_id"] for r in rows]
    assert [r["rank"] for r in rows] == sorted(r["rank"] for r in rows)
    for band in ("high", "middle", "low"):
        got = [r["laundering"] for r in rows if r["band"] == band]
        assert got.count(1) >= 4 and got.count(0) == 3
    assert len({r["alert_id"] for r in rows}) == len(rows) == 22
    assert select(packs, labels, {"laundering": 4, "false_alarm": 3}) == \
        select(packs, labels, {"laundering": 4, "false_alarm": 3})  # same seed, same choice


def test_investigator_drafts_only_the_listed_ids(packs, tmp_path):  # noqa: F811
    _, ps = packs
    alerts = tmp_path / "alerts.json"
    alerts.write_text(json.dumps(ps))
    ids = tmp_path / "ids.txt"
    ids.write_text(f"{ps[3]['alert_id']}\n{ps[1]['alert_id']}\n")
    client = FakeClient(report_citing([]))
    investigator.main(["--provider", "claude", "--alerts", str(alerts), "--out", str(tmp_path / "cases"),
                       "--ids", str(ids), "--limit", "50"], client)
    assert sorted(p.stem for p in (tmp_path / "cases").glob("*.json")) == sorted([ps[1]["alert_id"], ps[3]["alert_id"]])
    sent = "".join(m["content"] for call in client.calls for m in call["messages"])
    assert "launder" not in sent.lower()  # the labels used to pick never reach the AI
