"""Make a small FAKE dataset with the IBM columns, only to check that the code runs."""
from pathlib import Path

import numpy as np
import pandas as pd

HEADER = ["Timestamp", "From Bank", "Account", "To Bank", "Account", "Amount Received",
          "Receiving Currency", "Amount Paid", "Payment Currency", "Payment Format",
          "Is Laundering"]


def make(path, n=60000, chains=150, seed=0):
    rng = np.random.default_rng(seed)
    start, minutes, accounts = pd.Timestamp("2022-09-01"), 10 * 1440, 3000
    rows = []

    def add(minute, a, b, amount, fmt, label):
        ts = (start + pd.Timedelta(minutes=int(minute))).strftime("%Y/%m/%d %H:%M")
        rows.append([ts, f"{a % 20:03d}", f"A{a:06d}", f"{b % 20:03d}", f"A{b:06d}",
                     round(amount, 2), "US Dollar", round(amount, 2), "US Dollar", fmt, label])

    formats = ["Cheque", "Credit Card", "ACH", "Cash", "Wire"]
    for _ in range(n):
        a, b = rng.integers(accounts, size=2)
        add(rng.integers(minutes), a, b, rng.lognormal(6, 2), rng.choice(formats), 0)
    for _ in range(chains):  # money hops along 5 accounts within hours
        m, amount = rng.integers(minutes - 1500), rng.lognormal(9, 1)
        path_accounts = rng.integers(accounts, size=6)
        for a, b in zip(path_accounts, path_accounts[1:]):
            add(m, a, b, amount, rng.choice(["ACH", "Wire"]), 1)
            m, amount = m + rng.integers(10, 240), amount * 0.98
    for _ in range(40):  # thin tail that is all laundering, which the loader should drop
        a, b = rng.integers(accounts, size=2)
        add(minutes + rng.integers(3 * 1440), a, b, 5000, "ACH", 1)
    pd.DataFrame(rows, columns=HEADER).to_csv(path, index=False)


if __name__ == "__main__":
    target = Path(__file__).resolve().parent.parent / "data" / "sample_fake.csv"
    make(target)
    print("Wrote", target)
