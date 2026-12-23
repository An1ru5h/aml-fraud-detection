"""Features that use only what was known before each transaction."""
import numpy as np
import pandas as pd

DAY = 1440  # minutes


def _past_window(hist_key, hist_t, hist_amt, query_key, query_t, window=DAY):
    """Count and sum of a key's history in [t - window, t). Same-minute rows are excluded."""
    span = int(max(hist_t.max(), query_t.max())) + 2 * window + 1
    hist = hist_key.astype("int64") * span + hist_t + window
    order = np.argsort(hist, kind="stable")
    hist = hist[order]
    total = np.concatenate([[0.0], np.cumsum(hist_amt[order], dtype="float64")])
    query = query_key.astype("int64") * span + query_t + window
    hi = np.searchsorted(hist, query, side="left")
    lo = np.searchsorted(hist, query - window, side="left")
    return hi - lo, np.maximum(total[hi] - total[lo], 0)


def _codes(*columns):
    """Give the same integer to the same value across all the given columns."""
    codes, _ = pd.factorize(pd.concat(columns, ignore_index=True))
    return np.split(codes, len(columns))


def build(df):
    t = ((df["timestamp"] - df["timestamp"].min()).dt.total_seconds() // 60).to_numpy("int64")
    paid = df["amount_paid"].to_numpy("float64")
    received = df["amount_received"].to_numpy("float64")
    sender, receiver = _codes(df["sender"], df["receiver"])
    pay_cur, rec_cur = _codes(df["payment_currency"].astype(str),
                              df["receiving_currency"].astype(str))
    n_cur = int(max(pay_cur.max(), rec_cur.max())) + 1
    n_acc = int(max(sender.max(), receiver.max())) + 1
    # Amounts are only added up within one currency.
    out_key, in_key = sender * n_cur + pay_cur, receiver * n_cur + rec_cur
    pair = pd.factorize(sender.astype("int64") * n_acc + receiver)[0]
    ones = np.ones(len(df))

    out = pd.DataFrame(index=df.index)
    out["log_amount"] = np.log1p(paid)
    out["round_amount"] = (paid % 100 == 0).astype("int8")
    out["hour"] = df["timestamp"].dt.hour.astype("int8")
    out["same_bank"] = (df["from_bank"] == df["to_bank"]).astype("int8")
    out["self_transfer"] = (sender == receiver).astype("int8")
    out["currency_change"] = (pay_cur != rec_cur).astype("int8")
    out["payment_format"] = df["payment_format"]
    out["payment_currency"] = df["payment_currency"]

    out["sender_sent_24h"], _ = _past_window(sender, t, ones, sender, t)
    out["sender_got_24h"], _ = _past_window(receiver, t, ones, sender, t)
    out["receiver_got_24h"], _ = _past_window(receiver, t, ones, receiver, t)
    out["receiver_sent_24h"], _ = _past_window(sender, t, ones, receiver, t)
    out["pair_24h"], _ = _past_window(pair, t, ones, pair, t)

    n, sent = _past_window(out_key, t, paid, out_key, t)
    mean = np.divide(sent, n, out=np.full(len(df), np.nan), where=n > 0)
    out["amount_vs_usual"] = np.log1p(paid) - np.log1p(mean)
    # Money that came in recently and is now going out again: a classic layering sign.
    _, came_in = _past_window(in_key, t, received, out_key, t)
    out["pass_through"] = np.log1p(came_in) - np.log1p(paid)

    floats = out.select_dtypes("float64").columns
    out[floats] = out[floats].astype("float32")
    return out
