"""The transaction graph: accounts are nodes, transactions are edges.

For a transaction u -> v at minute t, its neighbourhood is the last K transactions
in [t - 24h, t) of four kinds: u sending, u receiving, v sending, v receiving.
Same-minute transactions are left out, as in features.py, so nothing from the
future or from the same minute can leak in. Labels are never used.
"""
import numpy as np
import pandas as pd
import torch

from features import DAY, _codes

SETS = ("sender_out", "sender_in", "receiver_out", "receiver_in")


def minutes(df):
    return ((df["timestamp"] - df["timestamp"].min()).dt.total_seconds() // 60).to_numpy("int64")


class Preprocessor:
    """Turn the step-1 features into model inputs. Fitted on training rows only."""

    def fit(self, X, rows):
        self.cats = [c for c in X.columns if isinstance(X[c].dtype, pd.CategoricalDtype)]
        # Category codes come from a fixed vocabulary, so a value first seen later
        # cannot shift the codes of earlier rows.
        self.vocab = {c: sorted(X.loc[rows, c].astype(str).unique()) for c in self.cats}
        num = self._numbers(X)[rows]
        self.mean = num.mean(0)
        self.std = num.std(0) + 1e-6
        return self

    @property
    def cat_sizes(self):
        return [len(self.vocab[c]) + 1 for c in self.cats]  # code 0 = not seen in training

    def _numbers(self, X):
        num = X.drop(columns=self.cats).astype("float64")
        for c in num.columns:
            if c.endswith("_24h"):
                num[c] = np.log1p(num[c])
        num["no_sending_history"] = num["amount_vs_usual"].isna().astype("float64")
        return num.fillna(0).to_numpy()

    def transform(self, X):
        num = ((self._numbers(X) - self.mean) / self.std).astype("float32")
        cat = np.stack([
            pd.Categorical(X[c].astype(str), categories=self.vocab[c]).codes.astype("int64") + 1
            for c in self.cats], axis=1)
        return num, cat


class TransactionGraph:
    """Looks up each transaction's recent neighbourhood, in batches, on CPU or GPU."""

    def __init__(self, df, num, cat, k=16, window=DAY, device="cpu"):
        t = minutes(df)
        sender, receiver = _codes(df["sender"], df["receiver"])
        span = int(t.max()) + 2 * window + 1
        tensor = lambda a: torch.as_tensor(np.ascontiguousarray(a), device=device)

        self.k, self.window = k, window
        self.t, self.sender, self.receiver = tensor(t), tensor(sender.astype("int64")), tensor(receiver.astype("int64"))
        self.num, self.cat = tensor(num), tensor(cat)

        # History sorted by (account, minute), once for senders and once for receivers.
        hist = {}
        for name, key in (("out", sender), ("in", receiver)):
            k_sorted = key.astype("int64") * span + t + window
            order = np.argsort(k_sorted, kind="stable")
            hist[name] = (order, k_sorted[order])

        self.sets = []
        for name in SETS:
            centre, direction = name.split("_")
            query = (sender if centre == "sender" else receiver).astype("int64") * span + t + window
            order, keys = hist[direction]
            hi = np.searchsorted(keys, query, side="left")           # excludes the same minute
            lo = np.searchsorted(keys, query - window, side="left")  # includes exactly 24h ago
            self.sets.append((tensor(order), tensor(lo), tensor(hi)))

    def gather(self, idx):
        """For rows idx, the most recent K neighbours of each kind (newest first)."""
        steps = torch.arange(1, self.k + 1, device=idx.device)
        t = self.t[idx]
        out = []
        for name, (order, lo, hi) in zip(SETS, self.sets):
            centre, direction = name.split("_")
            pos = hi[idx, None] - steps
            valid = pos >= lo[idx, None]
            nb = order[pos.clamp(min=0)]
            # The account on the far side of each neighbouring transaction.
            far = self.receiver[nb] if direction == "out" else self.sender[nb]
            other = self.receiver[idx] if centre == "sender" else self.sender[idx]
            out.append({
                "nb": nb, "valid": valid, "count": hi[idx] - lo[idx],
                "gap": t[:, None] - self.t[nb],
                "pair": far == other[:, None],
            })
        return out

    def inputs(self, idx):
        sets = []
        for g in self.gather(idx):
            sets.append({
                "num": self.num[g["nb"]], "cat": self.cat[g["nb"]], "valid": g["valid"],
                "gap": torch.log1p(g["gap"].clamp(min=0).float()) / float(np.log1p(self.window)),
                "pair": g["pair"].float(),
                "count": torch.log1p(g["count"].float()) / 5,
            })
        return self.num[idx], self.cat[idx], sets
