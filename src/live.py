"""Score payments one at a time, as they arrive, with the best trained model.

Set up once:  python src/team.py data/HI-Small_Trans.csv           (graph model + LightGBM, the best so far)
         or:  python src/live.py prepare data/HI-Small_Trans.csv   (graph model alone)
Replay:       python src/live.py replay --speed 300      (5 minutes of payments every second)
              python src/live.py replay --speed 0        (as fast as possible)
              python src/live.py replay --name gnn       (use the graph model alone)
Needs data/ledger.db (ledger.py) and a trained graph model (train_gnn.py).

There is no real bank feed here: replay streams the test period of IBM's synthetic data from the
ledger as if it were happening now. The ledger has no labels, so the engine cannot see the answers.

LiveScorer keeps only recent history and uses only earlier minutes, exactly like the training code,
so a payment gets the same score live as it does when the whole file is scored at once.
"""
import argparse
import json
import os
import sqlite3
import sys
import time
from collections import defaultdict, deque
from contextlib import closing
from datetime import datetime, timedelta
from itertools import islice
from pathlib import Path

import numpy as np
import pandas as pd
import torch

from features import DAY
from gnn import NeighbourhoodGNN
from graph import Preprocessor
from groups import group_alerts
from ledger import DB, ROOT, TIME

EPOCH = datetime(1970, 1, 1)
RECENT = 40  # payments kept for the feed on screen
SAMPLE = 8  # of them taken from each minute


def to_minute(text):
    return int((datetime.strptime(text, TIME) - EPOCH).total_seconds() // 60)


def to_text(minute):
    return (EPOCH + timedelta(minutes=int(minute))).strftime(TIME)


class Rolling:
    """How many and how much, per key, over the last `window` minutes."""

    def __init__(self, window):
        self.window, self.rows, self.total = window, {}, {}

    def add(self, key, t, amount=0.0):
        self.rows.setdefault(key, deque()).append((t, amount))
        self.total[key] = self.total.get(key, 0.0) + amount

    def look(self, key, t):
        q = self.rows.get(key)
        if q is None:
            return 0, 0.0
        while q and q[0][0] < t - self.window:
            self.total[key] -= q.popleft()[1]
        if not q:  # forget the key, which also clears any rounding left in the total
            del self.rows[key], self.total[key]
            return 0, 0.0
        return len(q), max(self.total[key], 0.0)

    def sweep(self, t):
        for key in list(self.rows):
            self.look(key, t)


class LiveScorer:
    """Give it payments in time order; it returns a score for each one straight away.

    A payment is a dict: id, t (minutes since 1970), sender and receiver (bank_account), paid,
    paid_currency, received, received_currency, format.
    """

    def __init__(self, model, pre, k=16, window=DAY, drop=(), device="cpu", partner=None):
        self.model, self.pre, self.k, self.window = model.to(device).eval(), pre, k, window
        self.drop, self.device = list(drop), device
        self.partner = partner  # a second model that shares the decision: see partner.py
        self.sent, self.got, self.pair = Rolling(DAY), Rolling(DAY), Rolling(DAY)
        self.paid_out, self.came_in = Rolling(DAY), Rolling(DAY)
        # Per account: (minute, row, account on the far side) of recent payments, oldest first.
        self.out, self.into = defaultdict(deque), defaultdict(deque)
        self.now, self.waiting, self.swept = None, [], None
        self.first = self.size = 0  # rows held are first .. first + size
        self.num = np.zeros((1024, len(pre.mean)), "float32")
        self.cat = np.zeros((1024, len(pre.cats)), "int64")
        self.time = np.zeros(1024, "int64")

    # ---------- history ----------
    def _advance(self, t):
        """Move the clock on. Payments from the minute that just ended become history."""
        if self.now is not None and t < self.now:
            raise ValueError(f"payment at {to_text(t)} arrived after {to_text(self.now)}; send them in time order")
        if t == self.now:
            return
        for p, row in self.waiting:
            s, r, at = p["sender"], p["receiver"], p["t"]
            self.sent.add(s, at)
            self.got.add(r, at)
            self.pair.add((s, r), at)
            self.paid_out.add((s, p["paid_currency"]), at, p["paid"])
            self.came_in.add((r, p["received_currency"]), at, p["received"])
            self.out[s].append((at, row, r))
            self.into[r].append((at, row, s))
        self.waiting, self.now = [], t
        if self.swept is None:
            self.swept = t
        elif t - self.swept >= 360:  # every six hours, forget what is too old to matter
            self._sweep(t)

    def _sweep(self, t):
        for part in (self.sent, self.got, self.pair, self.paid_out, self.came_in):
            part.sweep(t)
        for side in (self.out, self.into):
            for account in list(side):
                self._recent(side, account, t)
        old = int(np.searchsorted(self.time[:self.size], t - self.window, side="left"))
        if old:
            keep = self.size - old
            for a in (self.num, self.cat, self.time):
                a[:keep] = a[old:self.size].copy()
            self.first, self.size = self.first + old, keep
        self.swept = t

    def _recent(self, side, account, t):
        q = side.get(account)
        if q is None:
            return ()
        while q and q[0][0] < t - self.window:
            q.popleft()
        if not q:
            del side[account]
            return ()
        return q

    def _store(self, num, cat, t):
        need = self.size + len(num)
        if need > len(self.time):
            grow = max(need, 2 * len(self.time))
            for name in ("num", "cat", "time"):
                old = getattr(self, name)
                new = np.zeros((grow, *old.shape[1:]), old.dtype)
                new[:self.size] = old[:self.size]
                setattr(self, name, new)
        self.num[self.size:need], self.cat[self.size:need], self.time[self.size:need] = num, cat, t
        start, self.size = self.first + self.size, need
        return start

    # ---------- features: the same as features.build, from the rolling history ----------
    def _features(self, payments, t):
        c = defaultdict(list)
        hour = (t // 60) % 24
        for p in payments:
            s, r, paid = p["sender"], p["receiver"], p["paid"]
            n, total = self.paid_out.look((s, p["paid_currency"]), t)
            came = self.came_in.look((s, p["paid_currency"]), t)[1]
            log_paid = np.log1p(paid)
            c["log_amount"].append(log_paid)
            c["round_amount"].append(int(paid % 100 == 0))
            c["hour"].append(hour)
            c["same_bank"].append(int(s.split("_", 1)[0] == r.split("_", 1)[0]))
            c["self_transfer"].append(int(s == r))
            c["currency_change"].append(int(p["paid_currency"] != p["received_currency"]))
            c["payment_format"].append(p["format"])
            c["payment_currency"].append(p["paid_currency"])
            c["sender_sent_24h"].append(self.sent.look(s, t)[0])
            c["sender_got_24h"].append(self.got.look(s, t)[0])
            c["receiver_got_24h"].append(self.got.look(r, t)[0])
            c["receiver_sent_24h"].append(self.sent.look(r, t)[0])
            c["pair_24h"].append(self.pair.look((s, r), t)[0])
            c["amount_vs_usual"].append(log_paid - np.log1p(total / n) if n else np.nan)
            c["pass_through"].append(np.log1p(came) - log_paid)
        return pd.DataFrame(c)

    def _neighbours(self, payments, t):
        shape = (len(payments), 4, self.k)
        row, valid = np.zeros(shape, "int64"), np.zeros(shape, bool)
        gap, pair = np.zeros(shape, "float32"), np.zeros(shape, "float32")
        count = np.zeros(shape[:2], "float32")
        for i, p in enumerate(payments):
            s, r = p["sender"], p["receiver"]
            for j, (side, centre, other) in enumerate(((self.out, s, r), (self.into, s, r),
                                                       (self.out, r, s), (self.into, r, s))):
                q = self._recent(side, centre, t)
                count[i, j] = len(q)
                for n, (at, at_row, far) in enumerate(islice(reversed(q), self.k) if q else ()):
                    row[i, j, n], valid[i, j, n] = at_row - self.first, True
                    gap[i, j, n], pair[i, j, n] = t - at, far == other
        return row, valid, gap, pair, count

    @torch.no_grad()
    def _run(self, num, cat, near):
        row, valid, gap, pair, count = near
        put = lambda a: torch.as_tensor(a, device=self.device)
        sets = [{"num": put(self.num[row[:, j]]), "cat": put(self.cat[row[:, j]]), "valid": put(valid[:, j]),
                 "gap": put(np.log1p(gap[:, j]) / np.float32(np.log1p(self.window))), "pair": put(pair[:, j]),
                 "count": put(np.log1p(count[:, j]) / 5)} for j in range(4)]
        return torch.sigmoid(self.model(put(num), put(cat), sets)).float().cpu().numpy()

    def peek(self, p):
        """Score a made-up payment as if it arrived now, without adding it to anyone's history."""
        p = {**p, "t": self.now}
        X = self._features([p], self.now)
        num, cat = self.pre.transform(X.drop(columns=self.drop))
        got = self._run(num, cat, self._neighbours([p], self.now))
        return float((self.partner(X, got) if self.partner else got)[0])

    def add(self, payments, score=True):
        """Take payments in time order. Returns their scores, or None when only filling the history."""
        scores, start = [], 0
        while start < len(payments):
            t, end = payments[start]["t"], start + 1
            while end < len(payments) and payments[end]["t"] == t and end - start < 4096:
                end += 1
            batch = payments[start:end]
            self._advance(t)
            X = self._features(batch, t)
            num, cat = self.pre.transform(X.drop(columns=self.drop))
            if score:
                got = self._run(num, cat, self._neighbours(batch, t))
                scores.append(self.partner(X, got) if self.partner else got)
            first = self._store(num, cat, t)
            self.waiting += [(p, first + i) for i, p in enumerate(batch)]
            start = end
        return np.concatenate(scores) if scores else (np.zeros(0, "float32") if score else None)


# ---------- the saved model ----------
def save_setup(path, pre, settings, threshold, start):
    path.write_text(json.dumps({"cats": pre.cats, "vocab": pre.vocab, "mean": pre.mean.tolist(), "std": pre.std.tolist(),
                                "settings": settings, "threshold": threshold, "start": start}))


def load_scorer(setup, weights, device="cpu"):
    partner = None
    if "team" in setup:
        from partner import Partner
        partner = Partner(Path(weights).parent / setup["team"]["file"], setup["team"]["graph_weight"])
    pre = Preprocessor()
    pre.cats, pre.vocab = setup["cats"], setup["vocab"]
    pre.mean, pre.std = np.array(setup["mean"]), np.array(setup["std"])
    s = setup["settings"]
    model = NeighbourhoodGNN(len(pre.mean), pre.cat_sizes)
    model.load_state_dict(torch.load(weights, map_location=device))
    return LiveScorer(model, pre, s["k"], 60 * s.get("window_hours", 24), s.get("drop", []), device, partner)


def prepare(csv, reports, name="gnn"):
    """Work out the model's scaling from the training period, once, and save it beside the model."""
    from data import drop_thin_tail, load, time_split
    from features import build
    saved = json.loads((reports / f"{name}.json").read_text())
    df, _ = drop_thin_tail(load(csv))
    if saved["data"]["rows"] != len(df):
        raise SystemExit(f"reports/{name}.json is from other data. Run train_gnn.py on this file first.")
    train, _, test = time_split(df)
    X = build(df).drop(columns=saved["settings"].get("drop", []))
    save_setup(reports / f"{name}_live.json", Preprocessor().fit(X, train), saved["settings"], saved["threshold"],
               df["timestamp"][test].min().strftime(TIME))


# ---------- the replay ----------
class Feed:
    """Payments from the ledger, one minute at a time."""

    def __init__(self, db=DB):
        self.con = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)
        base, self.n = self.con.execute("SELECT base, n FROM info").fetchone()
        self.base = to_minute(base)
        self.names = [r[0] for r in self.con.execute("SELECT name FROM account ORDER BY id")]

    def close(self):
        self.con.close()

    def _first_at(self, minute):
        """The first payment at or after a minute. Ids are in time order, so a binary search works."""
        lo, hi = 0, self.n
        while lo < hi:
            mid = (lo + hi) // 2
            if self.con.execute("SELECT t FROM tx WHERE id = ?", (mid,)).fetchone()[0] < minute - self.base:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def minutes(self, start, end=None):
        stop = self._first_at(end) if end is not None else self.n
        now, batch = None, []
        for r in self.con.execute("SELECT * FROM tx WHERE id >= ? AND id < ? ORDER BY id", (self._first_at(start), stop)):
            t = r[1] + self.base
            if t != now and batch:
                yield now, batch
                batch = []
            now = t
            batch.append({"id": f"T{r[0]}", "t": t, "sender": self.names[r[2]], "receiver": self.names[r[3]], "paid": r[4],
                          "paid_currency": r[5], "received": r[6], "received_currency": r[7], "format": r[8]})
        if batch:
            yield now, batch


def show(p, score):
    """A payment in the same words as the evidence packs."""
    out = {"id": p["id"], "time": to_text(p["t"]), "from": p["sender"], "to": p["receiver"],
           "paid": f"{p['paid']:,.2f} {p['paid_currency']}", "format": p["format"], "model_score": round(float(score), 4)}
    if (p["paid"], p["paid_currency"]) != (p["received"], p["received_currency"]):
        out["received"] = f"{p['received']:,.2f} {p['received_currency']}"
    return out


class Output:
    """Files shared with the live screen: status.json (now), alerts.jsonl (every alert so far), and what the
    screen asks for: a file called stop, and payments to try in inbox/ (answers go to outbox/)."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "alerts.jsonl").write_text("")
        (self.folder / "stop").unlink(missing_ok=True)
        self.inbox, self.outbox = self.folder / "inbox", self.folder / "outbox"
        for box in (self.inbox, self.outbox):
            box.mkdir(exist_ok=True)
            for f in box.glob("*.json"):
                f.unlink(missing_ok=True)
        self.run = datetime.now().isoformat(timespec="seconds")  # tells one replay's decisions from another's

    def alerts(self, rows):
        with open(self.folder / "alerts.jsonl", "a", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)

    def stop_asked(self):
        return (self.folder / "stop").exists()

    def answer(self, scorer, threshold):
        """Score the payments that someone typed into the live screen."""
        for f in self.inbox.glob("*.json"):
            try:
                score = scorer.peek(json.loads(f.read_text(encoding="utf-8")))
                reply = {"score": round(score, 4), "alert": score >= threshold, "threshold": threshold,
                         "time": to_text(scorer.now)}
            except Exception as e:  # a bad request must not stop the replay
                reply = {"error": f"{type(e).__name__}: {e}"}
            tmp = self.outbox / (f.stem + ".tmp")
            tmp.write_text(json.dumps(reply), encoding="utf-8")
            os.replace(tmp, self.outbox / f.name)
            f.unlink(missing_ok=True)

    def status(self, **now):
        now = {"run": self.run, "updated": time.time(), **now}
        tmp = self.folder / "status.tmp"
        tmp.write_text(json.dumps(now))
        for _ in range(5):  # Windows refuses the swap for a moment while the screen is reading the file
            try:
                return os.replace(tmp, self.folder / "status.json")
            except PermissionError:
                time.sleep(0.05)


class Stopped(Exception):
    """Someone pressed Stop on the live screen."""


def replay(scorer, feed, start, threshold, out, speed=300.0, hours=None, say=print, model=""):
    """Stream payments from `start`. speed = simulated seconds per real second; 0 = no waiting."""
    end = start + int(hours * 60) if hours else None
    say("Loading the history just before the start; this can take a minute")
    shown = None
    for t, batch in feed.minutes(start - scorer.window - DAY, start):
        if t // 360 != shown:
            shown = t // 360
            say(f"  history up to {to_text(t)}")
            out.status(state="loading", time=to_text(t), model=model, threshold=threshold)
        if out.stop_asked():
            out.status(state="stopped", time=to_text(t), model=model, threshold=threshold)
            say("Stopped while loading the history")
            return []
        scorer.add(batch, score=False)

    scored, alerts, recent, slowest = 0, [], deque(maxlen=RECENT), 0.0
    began = last_status = time.perf_counter()
    state = "running"

    def report(minute):
        took = max(time.perf_counter() - began, 1e-9)
        out.status(state=state, time=to_text(minute), model=model, threshold=threshold, scored=scored, alerts=len(alerts),
                   cases=len(group_alerts([{"alert_id": a["id"], "transaction": a, "model": {"score": a["model_score"]}}
                                           for a in alerts])) if alerts else 0,
                   payments_per_second=round(scored / took), slowest_minute_ms=round(slowest * 1000), speed=speed,
                   recent=list(recent)[::-1])

    def check_screen():
        if out.stop_asked():
            raise Stopped
        if scorer.now is not None:
            out.answer(scorer, threshold)

    minute = start
    say(f"Live from {to_text(start)}")
    try:
        for minute, batch in feed.minutes(start, end):
            check_screen()
            while speed and (wait := (minute - start) * 60 / speed - (time.perf_counter() - began)) > 0:
                time.sleep(min(wait, 0.25))
                check_screen()
            tick = time.perf_counter()
            scores = scorer.add(batch)
            slowest = max(slowest, time.perf_counter() - tick)
            scored += len(batch)
            # A spread from across the minute: the file lists each minute's payments in blocks of one type.
            some = np.linspace(0, len(batch) - 1, min(SAMPLE, len(batch))).astype(int)
            recent.extend(show(batch[i], scores[i]) for i in some)
            new = [show(p, s) for p, s in zip(batch, scores) if s >= threshold]
            if new:
                alerts += new
                out.alerts(new)
                for a in new:
                    say(f"{a['time']}  ALERT {a['id']}  {a['from']} -> {a['to']}  {a['paid']}  score {a['model_score']:.3f}")
            if time.perf_counter() - last_status > 0.5:
                report(minute)
                last_status = time.perf_counter()
        state = "finished"
    except (KeyboardInterrupt, Stopped):
        state = "stopped"
    report(minute)
    took = time.perf_counter() - began
    say(f"{state.capitalize()}: {scored:,} payments, {len(alerts):,} alerts in {took:.0f}s "
        f"({scored / max(took, 1e-9):,.0f} a second; slowest minute took {slowest * 1000:.0f} ms)")
    return alerts


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["prepare", "replay"])
    ap.add_argument("csv", nargs="?", help="only for prepare")
    ap.add_argument("--reports", default=str(ROOT / "reports"))
    ap.add_argument("--ledger", default=str(DB))
    ap.add_argument("--name", help="which model; default team if it is set up, otherwise gnn")
    ap.add_argument("--start", help="like 2022-09-08 20:00; default the start of the test period")
    ap.add_argument("--hours", type=float, help="stop after this many simulated hours")
    ap.add_argument("--speed", type=float, default=300, help="simulated seconds per real second; 0 = as fast as possible")
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = ap.parse_args(argv)
    reports = Path(args.reports)
    if args.command == "prepare":
        if not args.csv:
            ap.error("prepare needs the CSV file")
        print("Working out the model's scaling; this takes a minute or two")
        name = args.name or "gnn"
        prepare(args.csv, reports, name)
        print("Saved", reports / f"{name}_live.json")
        return
    if args.speed < 0:
        ap.error("--speed can't be negative")
    name = args.name or ("team" if (reports / "team_live.json").exists() else "gnn")
    setup = reports / f"{name}_live.json"
    for needed, how in ((setup, "live.py prepare data/HI-Small_Trans.csv"), (Path(args.ledger), "ledger.py data/HI-Small_Trans.csv")):
        if not needed.exists():
            raise SystemExit(f"{needed} is missing. Run: python src/{how}")
    setup = json.loads(setup.read_text())
    model = "graph model + LightGBM" if "team" in setup else f"graph model alone ({name})"
    print("Model:", model)
    if args.start and to_minute(args.start) < to_minute(setup["start"]):
        raise SystemExit(f"Start at {setup['start']} or later: the model learned from earlier payments, "
                         "so its scores there would look better than they are.")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    with closing(Feed(args.ledger)) as feed:
        try:
            replay(load_scorer(setup, reports / f"{setup.get('graph', name)}_model.pt", args.device), feed,
                   to_minute(args.start or setup["start"]), setup["threshold"], Output(reports / "live"), args.speed, args.hours,
                   model=model)
        except KeyboardInterrupt:  # Ctrl+C before the replay began
            print("Stopped while loading the history")


if __name__ == "__main__":
    main()
