"""The website: the files it needs, and the Python that runs inside the browser."""
import ast
import importlib
import json
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
JS = (ROOT / "src/browser.js").read_text(encoding="utf-8")
FILES = re.findall(r'"([\w/]+\.(?:py|csv))"', JS.split("];")[0])


def test_every_file_the_website_needs_is_listed_and_there():
    assert all((ROOT / f).exists() for f in FILES)
    assert {f"checks/{p.name}" for p in (ROOT / "checks").glob("*.py")} <= set(FILES), "a new check must be added to FILES in src/browser.js"
    listed = {Path(f).stem for f in FILES}
    for f in FILES:
        if f.endswith(".py"):
            tree = ast.parse((ROOT / f).read_text(encoding="utf-8"))
            top = tree.body  # what is imported at the start; ledger.py imports one more only when it builds IBM's database
            used = {n.name.split(".")[0] for x in top if isinstance(x, ast.Import) for n in x.names}
            used |= {x.module.split(".")[0] for x in top if isinstance(x, ast.ImportFrom) and x.module}
            assert used <= listed | set(sys.stdlib_module_names) | {"pandas"}, (f, used)


def test_the_page_may_only_connect_to_itself_and_python():
    page = (ROOT / "index.html").read_text(encoding="utf-8")
    assert "connect-src 'self' https://cdn.jsdelivr.net/pyodide/;" in page and "'unsafe-inline'" not in page
    assert re.search(r'const PYTHON = "https://cdn\.jsdelivr\.net/pyodide/v[\d.]+/full/"', (ROOT / "web/checker.js").read_text(encoding="utf-8"))


def test_the_built_website_is_in_the_repository():
    page, app, css = [(ROOT / f).read_text(encoding="utf-8") for f in ("index.html", "site/app.js", "site/app.css")]
    for f in re.findall(r'(?:src|href)="(site/[^"]+)"', page):
        assert (ROOT / f).exists()
    for f in re.findall(r'url\("?(fonts/[^")]+)', css):
        assert (ROOT / "site" / f).exists()
    python = re.search(r'const PYTHON = "([^"]+)"', (ROOT / "web/checker.js").read_text(encoding="utf-8"))[1]
    assert python in app, "run: npm run build"


@pytest.fixture
def ask(tmp_path, monkeypatch):
    monkeypatch.setenv("AML_WORK", str(tmp_path))
    sys.modules.pop("browser", None)
    tab = importlib.import_module("browser")

    def ask(path, body=None):
        return json.loads(tab.ask(path, json.dumps(body)))
    ask.folder = tmp_path
    return ask


def checked(ask):
    while (s := ask("/page/state")["ok"])["left_to_check"]:
        pass
    return s


def test_the_ring_is_one_story_and_the_payroll_is_left_alone(ask):
    assert ask("/page/example")["ok"]["added"] == 476 and checked(ask)["example"] is True
    found = ask("/page/cases")["ok"]
    assert len(found) == 1 and found[0]["title"] == "Money went in a circle" and set(found[0]["alerts"]) == {"PAY-1276", "PAY-1294", "PAY-1301"}
    assert {"PAY-1272", "PAY-1292"} <= {p["id"] for p in found[0]["payments"]}
    assert "Clear the payments" in ask("/page/example")["error"]
    ask("/page/clear")
    assert ask("/page/state")["ok"]["payments"] == 0 and ask("/page/cases")["ok"] == []


def test_excel_file_with_other_names_and_no_ids(ask):
    df = pd.read_csv(ROOT / "examples/payments.csv")
    df["Date"] = pd.to_datetime(df["Date"])
    df = df.drop(columns="Payment ID").rename(columns={"From": "Debit Party", "To": "Credit Party"})
    for new in (476, 0):  # the second time, the same rows get the same ids
        df.to_excel(ask.folder / "file.xlsx", index=False)
        look = ask("/page/file", {"name": "file.xlsx"})["ok"]
        assert look["rows"] == 476 and look["guess"]["sender"] == "Debit Party" and "id" not in look["guess"]
        done = ask("/page/load", {"file": look["file"], "no_ids": True, "dates": None, "currency": None, "columns": {
            "time": "Date", "sender": "Debit Party", "receiver": "Credit Party", "amount": "Amount", "currency": "Currency"}})
        assert done["ok"]["added"] == new
    checked(ask)
    assert len(ask("/page/cases")["ok"]) == 1


def test_messages_are_plain(ask):
    f = ask.folder / "file.csv"
    f.write_text("id,date,from,to,amount\n1,03/04/2026,A,B,5\n")
    assert ask("/page/file", {"name": "file.csv"})["ok"]["dates_unclear"] is True
    body = {"file": "file.csv", "columns": {}}
    for more in ({}, {"currency": "AUD"}):
        assert "--" not in ask("/page/load", {**body, **more})["error"]
    assert ask("/page/load", {**body, "currency": "AUD", "dates": "day-first"})["ok"]["added"] == 1
    f.write_text("a,b\n")
    assert "no rows" in ask("/page/file", {"name": "file.csv"})["error"]
    (ask.folder / "file.xlsx").write_text("not a workbook")
    assert "could not be opened" in ask("/page/file", {"name": "file.xlsx"})["error"]


def test_two_equal_rows_are_two_payments():
    import load_csv
    df = pd.DataFrame({"a": ["1", "1", "2"]})
    ids = load_csv.make_ids(df)
    assert len(set(ids)) == 3 and ids == load_csv.make_ids(df)
