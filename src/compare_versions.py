"""Compare version A (one evidence pack) with version B (looks things up) on the same alerts.

Usage: python src/compare_versions.py
The true labels are only read here, after the reports are written.
"""
import argparse
import json
import sys
from pathlib import Path

from agent import found, problems
from investigator import ROOT, render

RECS = ("escalate", "needs_more_information", "close")


def load(folder):
    cases = (json.loads(f.read_text()) for f in sorted(Path(folder).glob("T*.json")))
    return {c["alert_id"]: c for c in cases}


def score(cases, labels, packs):
    """Counts for one version. An escalation is right when the alert is laundering."""
    table = {truth: {r: 0 for r in RECS} for truth in ("laundering", "false_alarm")}
    made_up = tokens = 0
    for aid, c in cases.items():
        table["laundering" if labels[aid] else "false_alarm"][c["report"]["recommendation"]] += 1
        shown = render(packs[aid]) + ("\n" + found(c) if "lookups" in c else "")
        p = problems(c["report"], shown)
        made_up += bool(p["unknown_ids"] or p["unknown_amounts"])
        tokens += c["usage"]["input_tokens"] + c["usage"]["output_tokens"]
    L, F = table["laundering"], table["false_alarm"]
    return {"table": table, "cases": len(cases), "escalations": L["escalate"] + F["escalate"],
            "escalations_right": L["escalate"], "clear_and_right": L["escalate"] + F["close"],
            "clear_and_wrong": F["escalate"] + L["close"],
            "undecided": L["needs_more_information"] + F["needs_more_information"],
            "reports_with_unknown_ids_or_amounts": made_up, "tokens_per_case": round(tokens / max(len(cases), 1))}


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    rep = ROOT / "reports"
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", default=str(rep / "cases"))
    ap.add_argument("--b", default=str(rep / "cases_b"))
    ap.add_argument("--reports", default=str(rep))
    args = ap.parse_args(argv)
    rep = Path(args.reports)
    packs = {p["alert_id"]: p for p in json.loads((rep / "alerts.json").read_text())}
    labels = json.loads((rep / "alert_labels.json").read_text())
    A, B = load(args.a), load(args.b)
    both = sorted(A.keys() & B.keys(), key=lambda i: packs[i]["model"]["rank"])
    if not both:
        raise SystemExit("No alert has a report from both versions yet.")
    A, B = {i: A[i] for i in both}, {i: B[i] for i in both}
    a, b = score(A, labels, packs), score(B, labels, packs)

    print(f"{len(both)} alerts done by both ({sum(labels[i] for i in both)} laundering)")
    models = {c["model"] for c in [*A.values(), *B.values()]}
    if len(models) > 1:
        print(f"WARNING: different AI models were used {sorted(models)}, so this does not compare the versions fairly")
    print(f"\n{'':42s}{'A':>8s}{'B':>8s}")
    for truth, title in (("laundering", "Laundering"), ("false_alarm", "False alarm")):
        for r in RECS:
            print(f"{title + ': ' + r.replace('_', ' '):42s}{a['table'][truth][r]:>8d}{b['table'][truth][r]:>8d}")
    for k, title in (("clear_and_right", "Clear answer, and right"), ("clear_and_wrong", "Clear answer, but wrong"),
                     ("undecided", "Undecided"),
                     ("reports_with_unknown_ids_or_amounts", "Reports with unknown ids or amounts"),
                     ("tokens_per_case", "Tokens per case")):
        print(f"{title:42s}{a[k]:>8,}{b[k]:>8,}")

    print("\nChanged recommendations:")
    for i in both:
        x, y = A[i]["report"]["recommendation"], B[i]["report"]["recommendation"]
        if x != y:
            print(f"  {i} ({'laundering' if labels[i] else 'false alarm'}): {x} -> {y}")
    print("\nThis is a small test: a difference of one or two cases can be luck.")
    (rep / "compare_versions.json").write_text(json.dumps({"alerts": both, "A": a, "B": b}, indent=1))


if __name__ == "__main__":
    main()
