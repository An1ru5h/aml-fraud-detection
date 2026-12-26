"""Compare trained graph models, for example with different look-back windows.

Usage: python src/compare_models.py
Pick a model by its validation score. Picking by the test score would make that score
look better than the model really is.
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def rows(reports):
    out = []
    for f in sorted(Path(reports).glob("gnn*.json")):
        r = json.loads(f.read_text())
        if "history" not in r or "gnn" not in r:
            continue
        s, g = r["settings"], r["gnn"]
        out.append({"name": f.stem, "window_hours": s.get("window_hours", 24), "drop": s.get("drop", []),
                    "data": (r["data"]["file"], r["data"]["rows"]), "validation": max(h["val_pr_auc"] for h in r["history"]),
                    "test": g["pr_auc"], "alerts": g["alerts"], "precision": g["precision"], "recall": g["recall"],
                    "false_alarms": g["false_alarms"]})
    return sorted(out, key=lambda x: -x["validation"])


def best(models):
    """The highest validation score among models that use every feature."""
    full = [m for m in models if not m["drop"]]
    return full[0] if full else None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--reports", default=str(ROOT / "reports"))
    models = rows(ap.parse_args(argv).reports)
    if not models:
        raise SystemExit("No trained graph models yet. Run train_gnn.py first.")
    if len({m["data"] for m in models}) > 1:
        print("WARNING: these models were trained on different data, so their scores can't be compared\n")
    print(f"{'model':18s}{'looks back':>12s}{'validation':>12s}{'test':>8s}{'right':>8s}{'caught':>8s}{'false alarms':>14s}")
    for m in models:
        print(f"{m['name']:18s}{str(m['window_hours']) + 'h':>12s}{m['validation']:>12.3f}{m['test']:>8.3f}"
              f"{m['precision']:>8.0%}{m['recall']:>8.0%}{m['false_alarms']:>14,}"
              + (f"   without {', '.join(m['drop'])}" if m["drop"] else ""))
    if best(models):
        print(f"\nBest by validation: {best(models)['name']}. A gap under about 0.02 can be luck: "
              "train both again with another --seed before switching.")


if __name__ == "__main__":
    main()
