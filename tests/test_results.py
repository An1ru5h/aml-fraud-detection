import json
import sys
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import results


def tx(i, score, a, b, kind="ACH"):
    return {"alert_id": f"T{i}", "model": {"score": score, "rank": i},
            "transaction": {"id": f"T{i}", "time": "2022-09-09 08:00", "from": a, "to": b, "paid": "1,250.50 US Dollar",
                            "format": kind}}


@pytest.fixture
def reports(tmp_path):
    def model(alerts, caught):
        return {"pr_auc": 0.4, "alerts": alerts, "caught": caught, "false_alarms": alerts - caught, "recall": caught / 4,
                "precision": caught / alerts, "review_budget": {"100": {"precision": 0.9, "recall": 0.1}}}
    files = {
        "gnn.json": {"data": {"test_rows": 100, "test_laundering_rate": 0.04}, "gnn": model(3, 2), "xgboost": model(4, 1)},
        "alerts.json": [tx(1, 0.9, "A", "H"), tx(2, 0.8, "B", "H"), tx(3, 0.7, "X", "Y", "Cheque")],
        "alert_labels.json": {"T1": 1, "T2": 1, "T3": 0},
        "baseline_analysis.json": {"breakdowns": {"payment_format": {
            "ACH": {"transactions": 50, "laundering": 3}, "Cheque": {"transactions": 49, "laundering": 1},
            "Wire": {"transactions": 1, "laundering": 0}}}}}
    for name, content in files.items():
        (tmp_path / name).write_text(json.dumps(content))
    return tmp_path


def test_tables_agree_with_each_other(reports):
    a = results.alerts(reports)
    m = results.models(reports).set_index("model").loc["Graph model"]
    t = results.payment_types(reports, a).set_index("payment_type")
    assert len(a) == m["alerts"] and (a["outcome"] == "Laundering").sum() == m["caught"] == t["caught"].sum()
    assert m["missed"] == t["missed"].sum() == 2 and t["laundering"].sum() == m["laundering"] == 4
    assert t.loc["Cheque", "share_caught"] == 0 and pd.isna(t.loc["Wire", "share_caught"])
    assert a["case_id"].tolist() == ["T1", "T1", "T3"] and a["amount"][0] == 1250.50 and a["currency"][0] == "US Dollar"


def test_export_writes_files_power_bi_can_read(reports):
    results.export(reports, reports / "powerbi")
    back = pd.read_csv(reports / "powerbi" / "alerts.csv")
    assert len(back) == 3 and back["amount"].dtype == float and set(back["human_decision"]) == {"not reviewed"}


def test_performance_page(reports, monkeypatch):
    monkeypatch.setenv("REVIEW_REPORTS", str(reports))
    page = str(ROOT / "app" / "pages" / "Model_performance.py")
    at = AppTest.from_file(page, default_timeout=60).run()
    assert not at.exception and "67% fewer" in at.title[0].value
    assert at.metric[0].value == "3"
    (reports / "gnn.json").unlink()
    at = AppTest.from_file(page, default_timeout=60).run()
    assert not at.exception and "gnn.json" in at.info[0].value
