"""Check drafted case reports against the true labels and against their own evidence.

Usage: python src/check_reports.py [--cases reports/cases] [--compare reports/cases_v1]
The labels are only read here, after drafting; the investigator never sees them.
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from investigator import evidence_ids, render

ROOT = Path(__file__).resolve().parent.parent
AMOUNT = re.compile(r"\d{1,3}(?:,\d{3})*\.\d{2}")
ORDER_WORDS = re.compile(r"\b(before|after|then|followed|preceded|preceding|prior|immediately|subsequent\w*|"
                         r"later|earlier|next)\b", re.I)


def same_minute_ids(pack):
    return {tx["id"] for tx in pack.get("during", {}).get("same_minute", {}).get("shown", [])}


def order_claims(report, pack):
    """Sentences that cite a same-minute transaction and also use ordering words."""
    ids = same_minute_ids(pack)
    if not ids:
        return []
    texts = [report["summary"], report["narrative"], *report["mitigating_factors"]]
    texts += [f["finding"] + " " + " ".join(f["transaction_ids"]) for f in report["evidence"]]
    sentences = [s for t in texts for s in re.split(r"(?<=[.;])\s+", t)]
    return [s for s in sentences if any(i in s for i in ids) and ORDER_WORDS.search(s)]


def check(case, pack):
    r = case["report"]
    prose = " ".join([r["summary"], r["narrative"], *r["mitigating_factors"],
                      *(f["finding"] for f in r["evidence"])])
    text = render(pack)
    cited = {i for f in r["evidence"] for i in f["transaction_ids"]}
    return {
        "recommendation": r["recommendation"], "risk": r["risk_level"],
        "unknown_ids": sorted(cited - evidence_ids(pack)),
        "amounts_not_in_evidence": sorted({a for a in AMOUNT.findall(prose) if a not in text}),
        "cites_same_minute": sorted(cited & same_minute_ids(pack)),
        "order_claims_on_same_minute": order_claims(r, pack),
    }


def load(cases_dir):
    return {json.loads(f.read_text())["alert_id"]: json.loads(f.read_text())
            for f in sorted(Path(cases_dir).glob("T*.json"))}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--reports", default=str(ROOT / "reports"))
    ap.add_argument("--cases", default=None)
    ap.add_argument("--compare", default=None, help="an older cases folder to compare with")
    args = ap.parse_args()
    rep = Path(args.reports)
    cases = load(args.cases or rep / "cases")
    packs = {p["alert_id"]: p for p in json.loads((rep / "alerts.json").read_text())}
    labels = json.loads((rep / "alert_labels.json").read_text())
    bands = {r["alert_id"]: r["band"] for r in json.loads((rep / "eval_selection.json").read_text())} \
        if (rep / "eval_selection.json").exists() else {}

    rows = []
    for aid, case in cases.items():
        c = check(case, packs[aid])
        rows.append({"alert_id": aid, "band": bands.get(aid, "?"), "rank": packs[aid]["model"]["rank"],
                     "truth": "laundering" if labels[aid] else "false alarm", **c})
    rows.sort(key=lambda r: r["rank"])

    print(f"{'alert':10s} {'band':6s} {'rank':>4s}  {'truth':11s} {'AI says':24s} problems")
    for r in rows:
        problems = []
        if r["unknown_ids"]:
            problems.append(f"unknown ids {r['unknown_ids']}")
        if r["amounts_not_in_evidence"]:
            problems.append(f"amounts not in evidence {r['amounts_not_in_evidence']}")
        if r["order_claims_on_same_minute"]:
            problems.append(f"{len(r['order_claims_on_same_minute'])} ordering claim(s) on same-minute ids")
        print(f"{r['alert_id']:10s} {r['band']:6s} {r['rank']:>4d}  {r['truth']:11s} "
              f"{r['recommendation'] + ', ' + r['risk']:24s} {'; '.join(problems) or '-'}")

    print("\nAI recommendation by truth:")
    table = Counter((r["truth"], r["recommendation"]) for r in rows)
    for truth in ("laundering", "false alarm"):
        n = sum(v for (t, _), v in table.items() if t == truth)
        parts = ", ".join(f"{rec} {table[(truth, rec)]}" for rec in ("escalate", "needs_more_information", "close"))
        print(f"  {truth:11s} ({n}): {parts}")
    for r in rows:
        for s in r["order_claims_on_same_minute"]:
            print(f"\n{r['alert_id']} ordering claim to check by hand: {s}")

    if args.compare:
        print("\nBefore and after the same-minute fix:")
        for aid, old in load(args.compare).items():
            new = cases.get(aid)
            if not new:
                continue
            o, n = old["report"], new["report"]
            print(f"  {aid} ({'laundering' if labels[aid] else 'false alarm'}): "
                  f"{o['recommendation']}/{o['risk_level']} -> {n['recommendation']}/{n['risk_level']}; "
                  f"cites same-minute: {check(new, packs[aid])['cites_same_minute']}")
            for label, rep_ in (("old", o), ("new", n)):
                for m in rep_["mitigating_factors"]:
                    print(f"     {label} against: {m}")

    (rep / "report_check.json").write_text(json.dumps(rows, indent=1))
    print("\nSaved to", rep / "report_check.json")


if __name__ == "__main__":
    main()
