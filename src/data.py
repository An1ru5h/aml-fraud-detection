"""Load IBM AML transactions and split them by time."""
import pandas as pd

COLUMNS = [
    "timestamp", "from_bank", "from_account", "to_bank", "to_account",
    "amount_received", "receiving_currency", "amount_paid",
    "payment_currency", "payment_format", "is_laundering",
]


def load(path):
    # The raw file has two columns called "Account", so names are set by position.
    df = pd.read_csv(path, header=0, names=COLUMNS, dtype={
        "from_bank": str, "to_bank": str, "from_account": str, "to_account": str,
        "receiving_currency": "category", "payment_currency": "category",
        "payment_format": "category", "is_laundering": "int8",
    })
    df["timestamp"] = pd.to_datetime(df["timestamp"], format="%Y/%m/%d %H:%M")
    # An account number is only unique inside its bank.
    df["sender"] = df["from_bank"] + "_" + df["from_account"]
    df["receiver"] = df["to_bank"] + "_" + df["to_account"]
    df = df.drop(columns=["from_account", "to_account"])
    return df.sort_values("timestamp", kind="stable").reset_index(drop=True)


def drop_thin_tail(df, min_share=0.05):
    """Drop the last days if they have almost no traffic.

    When a simulation winds down, the leftover days can be nearly all laundering.
    Testing on them would make any model look far better than it is.
    """
    day = df["timestamp"].dt.normalize()
    counts = day.value_counts().sort_index()
    busy = counts[counts >= min_share * counts.median()]
    keep = day <= busy.index.max()
    return df[keep].reset_index(drop=True), int((~keep).sum())


def time_split(df, train=0.6, val=0.2):
    """Oldest rows train, next rows tune, newest rows test. A minute is never shared."""
    t1 = df["timestamp"].iloc[int(len(df) * train)]
    t2 = df["timestamp"].iloc[int(len(df) * (train + val))]
    ts = df["timestamp"]
    return (ts < t1).to_numpy(), ((ts >= t1) & (ts < t2)).to_numpy(), (ts >= t2).to_numpy()
