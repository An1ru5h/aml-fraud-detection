"""Live use: new files, new alerts, and nothing raised twice."""
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
import load_csv  # noqa: E402
import watch  # noqa: E402
from books import Books  # noqa: E402

HEAD = "id,time,sender,receiver,amount,currency\n"
IN = "".join(f"P{i},2026-12-28T09:0{i},S{i},Mule,9{i}00,AUD\n" for i in range(1, 5))
BACK = "P5,2026-12-28T11:00,Mule,Shell,37500,AUD\nP6,2026-12-28T15:00,Shell,S1,37000,AUD\n"


@pytest.fixture
def books(tmp_path):
    return Books(tmp_path / "b.db", create=True)


def reasons(books):
    return {books.outside(p["alert_id"]): p["reason"] for p in books.packs()}


def test_the_example_ring_is_found_without_any_given_alerts(books):
    books.add_payments(load_csv.payments(ROOT / "examples/payments.csv")[0])
    watch.scan(books)
    found = reasons(books)
    assert "came_back" in found["PAY-1301"] and any("just_under_limit" in r for r in found.values())
    assert len(found) <= 8, found


def test_files_that_arrive_and_grow(books, tmp_path):
    folder, said = tmp_path / "in", []
    folder.mkdir()
    box, f = watch.Folder(books, folder), folder / "bank.csv"
    f.write_text(HEAD + IN)
    assert box.look(said.append) == []                      # it may still be being written
    assert len(box.look(said.append)) == 1                  # one alert for the pattern, on the third payment
    assert box.look(said.append) == [] and list(reasons(books)) == ["P3"]
    f.write_text(HEAD + IN + BACK)
    box.look(said.append)
    new = box.look(said.append)
    assert reasons(books) == {"P3": "Found by checks: just_under_limit", "P5": "Found by checks: passed_on", "P6": "Found by checks: came_back"}
    assert "P6" in watch.describe(books, new) and "ending where it started" in watch.describe(books, new)
    assert said == ["bank.csv: 4 new payments", "bank.csv: 2 new payments"]


def test_a_bad_file_does_not_stop_the_others(books, tmp_path):
    said, box = [], watch.Folder(books, tmp_path)
    (tmp_path / "a.csv").write_text("nothing,useful\n1,2\n")
    (tmp_path / "b.csv").write_text(HEAD + IN)
    for _ in range(4):
        box.look(said.append)
    assert len(said) == 2 and "a.csv was not read" in said[0] and said[1] == "b.csv: 4 new payments"
    (tmp_path / "a.csv").write_text(HEAD + BACK)             # fixed: read again
    box.look(said.append), box.look(said.append)
    assert said[2] == "a.csv: 2 new payments"


def test_only_what_was_known_then_counts_and_own_alerts_stay(books, tmp_path):
    f = tmp_path / "x.csv"
    f.write_text(HEAD + IN + BACK)
    books.add_payments(load_csv.payments(f)[0])
    books.add_alerts([{"payment_id": "P3", "score": 0.99, "reason": "From my bank"}])
    watch.scan(books)
    found = reasons(books)
    assert found["P3"] == "From my bank" and "P1" not in found and "P2" not in found
    assert watch.scan(books) == []


def test_api_finds_alerts_by_itself(books):
    from fastapi.testclient import TestClient
    from api import create
    pay = [dict(zip(HEAD.strip().split(","), line.split(","))) for line in (IN + BACK).split()]
    with TestClient(create(books, "k", lambda *a: None, find_alerts=True), headers={"X-API-Key": "k"}) as c:
        assert c.post("/v1/payments", json={"payments": pay}).status_code == 201
        for _ in range(100):
            got = c.get("/v1/alerts?newest=true").json()
            if got["total"] == 3:
                break
            time.sleep(0.1)
        assert [a["id"] for a in got["alerts"]] == ["P6", "P5", "P3"]
        assert c.get("/v1/payments/P1/checks").status_code == 200


def test_latest_payments(books, tmp_path):
    f = tmp_path / "x.csv"
    f.write_text(HEAD + IN + BACK)
    assert books.latest()["payments"] == []
    books.add_payments(load_csv.payments(f)[0])
    assert [p["id"] for p in books.outside(books.latest(2))["payments"]] == ["P6", "P5"]
