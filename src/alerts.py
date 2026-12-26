"""Score every transaction with the graph model and write an evidence pack for each alert.

Usage: python src/alerts.py data/HI-Small_Trans.csv
Run train_gnn.py first. Writes:
  reports/alerts.json        what the investigator sees, one pack per alert
  reports/alert_labels.json  the true answers, kept apart so the investigator never sees
                             them; only used to check its reports afterwards
"""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

from data import drop_thin_tail, load, time_split
from features import DAY, build
from gnn import NeighbourhoodGNN
from graph import Preprocessor, TransactionGraph, minutes
from train_gnn import predict

ROOT = Path(__file__).resolve().parent.parent
SHOW = 16  # transactions listed per group; the full count is always given


class Evidence:
    """Builds evidence packs from the data, the step-1 features and the model's scores."""

    def __init__(self, df, X, scores):
        self.df, self.X, self.scores = df, X, scores
        self.t = minutes(df)
        self.by = {role: df.groupby(role, sort=False).indices for role in ("sender", "receiver")}
        self.time = df["timestamp"].dt.strftime("%Y-%m-%d %H:%M").to_numpy()
        self.cols = {c: df[c].to_numpy() for c in (
            "sender", "receiver", "amount_paid", "payment_currency",
            "amount_received", "receiving_currency", "payment_format")}

    def tx(self, i):
        c = self.cols
        row = {
            "id": f"T{i}", "time": self.time[i], "from": c["sender"][i], "to": c["receiver"][i],
            "paid": f"{c['amount_paid'][i]:,.2f} {c['payment_currency'][i]}",
            "format": str(c["payment_format"][i]),
            "model_score": round(float(self.scores[i]), 3),
        }
        if (c["amount_received"][i] != c["amount_paid"][i]
                or c["receiving_currency"][i] != c["payment_currency"][i]):
            row["received"] = f"{c['amount_received'][i]:,.2f} {c['receiving_currency'][i]}"
        return row

    def _rows(self, role, account):
        rows = self.by[role].get(account, np.empty(0, dtype=np.int64))
        return rows, self.t[rows]  # rows are in time order, so the times are sorted

    def _same_minute(self, i, s, r, t):
        """Every other transaction of the sender or receiver in the alert's own minute.

        Timestamps only go to the minute, so the order of these relative to the alert is
        unknown. The model never sees them; an investigator should.
        """
        found = set()
        for role in ("sender", "receiver"):
            for account in (s, r):
                rows, ts = self._rows(role, account)
                found.update(rows[np.searchsorted(ts, t, "left"):np.searchsorted(ts, t, "right")].tolist())
        found.discard(int(i))
        rows = sorted(found)
        return {"total": len(rows), "shown": [self.tx(j) for j in rows[:SHOW]]}

    def _window(self, role, account, t, after):
        rows, ts = self._rows(role, account)
        if after:
            rows = rows[np.searchsorted(ts, t, "right"):np.searchsorted(ts, t + DAY, "right")]
        else:  # [t - 24h, t), same minute left out: exactly what the model saw
            rows = rows[np.searchsorted(ts, t - DAY, "left"):np.searchsorted(ts, t, "left")][::-1]
        return {"total": int(len(rows)), "shown": [self.tx(j) for j in rows[:SHOW]]}

    def pack(self, i, rank, n_test, threshold):
        s, r, t = self.cols["sender"][i], self.cols["receiver"][i], self.t[i]
        x = self.X.iloc[i]
        paid = float(self.cols["amount_paid"][i])
        log_paid = np.log1p(paid)
        usual = None if np.isnan(x["amount_vs_usual"]) else float(np.expm1(log_paid - x["amount_vs_usual"]))
        return {
            "alert_id": f"T{i}",
            "transaction": self.tx(i),
            "model": {"score": round(float(self.scores[i]), 4), "threshold": round(threshold, 4),
                      "rank": int(rank), "out_of": int(n_test)},
            "features": {
                "same_bank": bool(x["same_bank"]), "self_transfer": bool(x["self_transfer"]),
                "currency_change": bool(x["currency_change"]), "round_amount": bool(x["round_amount"]),
                "hour": int(x["hour"]),
                "sender_sent_24h": int(x["sender_sent_24h"]), "sender_received_24h": int(x["sender_got_24h"]),
                "receiver_received_24h": int(x["receiver_got_24h"]), "receiver_sent_24h": int(x["receiver_sent_24h"]),
                "same_pair_24h": int(x["pair_24h"]),
                "sender_average_payment_24h": None if usual is None else round(usual, 2),
                "money_into_sender_24h_same_currency": round(float(np.expm1(x["pass_through"] + log_paid)), 2),
            },
            "before": {  # the 24 hours before: what the model saw
                "sender_sent": self._window("sender", s, t, after=False),
                "sender_received": self._window("receiver", s, t, after=False),
                "receiver_sent": self._window("sender", r, t, after=False),
                "receiver_received": self._window("receiver", r, t, after=False),
            },
            "during": {  # the alert's own minute, order unknown: not seen by the model
                "same_minute": self._same_minute(i, s, r, t),
            },
            "after": {  # the 24 hours after: not seen by the model, but an investigator would look
                "receiver_sent": self._window("sender", r, t, after=True),
                "sender_sent": self._window("sender", s, t, after=True),
            },
        }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--out", default=str(ROOT / "reports"))
    ap.add_argument("--name", default="gnn", help="which trained graph model to use")
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = ap.parse_args()
    out = Path(args.out)
    saved = json.loads((out / f"{args.name}.json").read_text())
    settings = saved["settings"]

    print("Loading", args.csv)
    df, _ = drop_thin_tail(load(args.csv))
    if saved["data"]["file"] != Path(args.csv).name or saved["data"]["rows"] != len(df):
        raise SystemExit(f"reports/{args.name}.json is from other data. Run train_gnn.py on this file first.")
    y = df["is_laundering"].to_numpy()
    train, _, test = time_split(df)

    print("Scoring every transaction")
    X = build(df)
    Xm = X.drop(columns=settings.get("drop", []))
    pre = Preprocessor().fit(Xm, train)  # same fit as in training: same rows, same data
    num, cat = pre.transform(Xm)
    graph = TransactionGraph(df, num, cat, k=settings["k"], window=60 * settings.get("window_hours", 24),
                             device=args.device)
    del num, cat
    model = NeighbourhoodGNN(graph.num.shape[1], pre.cat_sizes).to(args.device)
    model.load_state_dict(torch.load(out / f"{args.name}_model.pt", map_location=args.device))
    scores = predict(model, graph, np.ones(len(df), bool), 4 * settings["batch"])
    del graph

    threshold = saved["threshold"]
    test_rows = np.flatnonzero(test)
    order = test_rows[np.argsort(-scores[test_rows], kind="stable")]
    alerts = order[scores[order] >= threshold]
    print(f"{len(alerts):,} alerts in the test period; building evidence")

    ev = Evidence(df, X, scores)
    packs = [ev.pack(i, rank + 1, len(test_rows), threshold) for rank, i in enumerate(alerts)]
    (out / "alerts.json").write_text(json.dumps(packs, indent=1))
    (out / "alert_labels.json").write_text(json.dumps({f"T{i}": int(y[i]) for i in alerts}, indent=1))
    print(f"Saved {len(packs):,} evidence packs to", out / "alerts.json")


if __name__ == "__main__":
    main()
