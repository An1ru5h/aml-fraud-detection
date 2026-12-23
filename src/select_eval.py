"""Pick alerts for checking the investigator: high, middle and low scores, laundering and false alarms.

Usage: python src/select_eval.py
Uses the true labels to pick, so the set has both kinds of case in every score band. Writes:
  reports/eval_ids.txt         alert ids only: this is all the investigator is given
  reports/eval_selection.json  the ids with their band and true label, for checking afterwards
"""
import argparse
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BANDS = ("high", "middle", "low")


def select(packs, labels, per_band, always=(), seed=0):
    """packs are in rank order. Returns [{alert_id, band, rank, score, laundering}]."""
    rng = np.random.default_rng(seed)
    thirds = np.array_split(np.arange(len(packs)), 3)
    band_of = {packs[i]["alert_id"]: band for band, idx in zip(BANDS, thirds) for i in idx}
    chosen = list(always)
    for band, idx in zip(BANDS, thirds):
        ids = [packs[i]["alert_id"] for i in idx if packs[i]["alert_id"] not in always]
        for label, n in ((1, per_band["laundering"]), (0, per_band["false_alarm"])):
            pool = [a for a in ids if labels[a] == label]
            chosen += list(rng.choice(pool, size=min(n, len(pool)), replace=False))
    rank = {p["alert_id"]: p for p in packs}
    out = [{"alert_id": str(a), "band": band_of[a], "rank": rank[a]["model"]["rank"],
            "score": rank[a]["model"]["score"], "laundering": int(labels[a])} for a in chosen]
    return sorted(out, key=lambda r: r["rank"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reports", default=str(ROOT / "reports"))
    ap.add_argument("--laundering", type=int, default=4, help="real laundering cases per band")
    ap.add_argument("--false-alarms", type=int, default=3, help="false alarms per band")
    ap.add_argument("--always", default="T4455791,T4942163,T4976577",
                    help="alerts to include whatever happens (the first three drafted)")
    args = ap.parse_args()
    out = Path(args.reports)
    packs = json.loads((out / "alerts.json").read_text())
    labels = json.loads((out / "alert_labels.json").read_text())

    always = [a for a in args.always.split(",") if a]
    rows = select(packs, labels, {"laundering": args.laundering, "false_alarm": args.false_alarms}, always)
    (out / "eval_selection.json").write_text(json.dumps(rows, indent=1))
    (out / "eval_ids.txt").write_text("\n".join(r["alert_id"] for r in rows) + "\n")

    for band in BANDS:
        band_rows = [r for r in rows if r["band"] == band]
        bad = sum(1 - r["laundering"] for r in band_rows)
        ranks = [r["rank"] for r in band_rows]
        print(f"{band:6s}: {len(band_rows)} alerts ({len(band_rows) - bad} laundering, {bad} false alarms), "
              f"ranks {min(ranks)}-{max(ranks)}")
    print(f"{len(rows)} alerts in", out / "eval_ids.txt")


if __name__ == "__main__":
    main()
