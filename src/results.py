"""The project's results as small tables, for the performance page and for Power BI.

Export for Power BI:  python src/results.py        (writes CSV files to reports/powerbi/)
Uses the true labels, so only show these after the reviewing is done.
"""
import argparse
import json
from pathlib import Path

import pandas as pd

from groups import group_alerts
from review_store import alert_status, load_cases

ROOT = Path(__file__).resolve().parent.parent
MODELS = {"xgboost": "XGBoost", "gnn": "Graph model"}


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def models(reports):
    """One row per model, both scored on the same test period."""
    r = _read(Path(reports) / "gnn.json")
    laundering = round(r["data"]["test_rows"] * r["data"]["test_laundering_rate"])
    return pd.DataFrame([{
        "model": title, "pr_auc": r[k]["pr_auc"], "alerts": r[k]["alerts"], "caught": r[k]["caught"],
        "false_alarms": r[k]["false_alarms"], "missed": laundering - r[k]["caught"], "laundering": laundering,
        "precision": r[k]["precision"], "recall": r[k]["recall"]} for k, title in MODELS.items() if k in r])


def review_budget(reports):
    """If the team reads only the top k alerts, what share are laundering?"""
    r = _read(Path(reports) / "gnn.json")
    return pd.DataFrame([{"model": title, "alerts_read": int(k), "share_right": v["precision"], "share_of_laundering_found": v["recall"]}
                         for m, title in MODELS.items() if m in r for k, v in r[m]["review_budget"].items()])


def alerts(reports, cases_dir=None):
    """One row per alert from the graph model, with its case, outcome and any human decision."""
    reports = Path(reports)
    packs, labels = _read(reports / "alerts.json"), _read(reports / "alert_labels.json")
    case_of = {a: (g[0], len(g)) for g in group_alerts(packs) for a in g}
    cases_dir = Path(cases_dir or reports / "cases")
    drafted = load_cases(cases_dir, {}) if cases_dir.exists() else []
    status = alert_status(cases_dir, drafted)
    advice = {c["alert_id"]: c["report"]["recommendation"] for c in drafted}
    rows = []
    for p in packs:
        t, a = p["transaction"], p["alert_id"]
        amount, currency = t["paid"].split(" ", 1)
        rows.append({"alert_id": a, "time": t["time"], "date": t["time"][:10], "sender": t["from"], "receiver": t["to"],
                     "amount": float(amount.replace(",", "")), "currency": currency, "payment_type": t["format"],
                     "score": p["model"]["score"], "rank": p["model"]["rank"], "case_id": case_of[a][0],
                     "alerts_in_case": case_of[a][1], "outcome": "Laundering" if labels[a] else "False alarm",
                     "ai_recommendation": advice.get(a, ""), "human_decision": status.get(a, "not reviewed")})
    return pd.DataFrame(rows)


def payment_types(reports, alert_table):
    """Laundering, caught and false alarms by payment type for the graph model."""
    base = _read(Path(reports) / "baseline_analysis.json")["breakdowns"]["payment_format"]
    hit = alert_table[alert_table["outcome"] == "Laundering"].groupby("payment_type").size()
    miss = alert_table[alert_table["outcome"] == "False alarm"].groupby("payment_type").size()
    return pd.DataFrame([{
        "payment_type": k, "transactions": v["transactions"], "laundering": v["laundering"], "caught": int(hit.get(k, 0)),
        "missed": v["laundering"] - int(hit.get(k, 0)), "false_alarms": int(miss.get(k, 0)),
        "share_caught": int(hit.get(k, 0)) / v["laundering"] if v["laundering"] else None} for k, v in base.items()])


def export(reports, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    a = alerts(reports)
    tables = {"models": models(reports), "review_budget": review_budget(reports), "alerts": a,
              "payment_types": payment_types(reports, a)}
    for name, table in tables.items():
        table.to_csv(out / f"{name}.csv", index=False, encoding="utf-8-sig")
    return tables


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reports", default=str(ROOT / "reports"))
    args = ap.parse_args()
    folder = Path(args.reports) / "powerbi"
    for name, table in export(args.reports, folder).items():
        print(f"{name}.csv: {len(table):,} rows")
    print("Saved to", folder)
