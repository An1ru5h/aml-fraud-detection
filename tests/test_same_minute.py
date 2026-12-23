"""A same-minute currency conversion, like alert T4976577: the sender turns yen into euros and
pays the euros out in the same minute. The investigator must see the conversion, labelled as
order unknown; the scoring model must not."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from alerts import Evidence
from data import load
from features import build
from graph import Preprocessor, TransactionGraph
from make_sample import HEADER
import investigator

ROWS = [  # time, from bank, from account, to bank, to account, received, currency, paid, currency, format
    ("2022/09/10 09:00", "011", "C", "011", "A", 100.00, "Yen", 100.00, "Yen", "ACH"),
    ("2022/09/10 11:23", "011", "A", "012", "X", 50.00, "Euro", 50.00, "Euro", "ACH"),
    ("2022/09/10 11:24", "011", "A", "006", "B", 15470.19, "Euro", 15470.19, "Euro", "ACH"),   # the alert
    ("2022/09/10 11:24", "011", "A", "011", "A", 15470.19, "Euro", 1910660.64, "Yen", "ACH"),  # the conversion
    ("2022/09/10 11:24", "020", "D", "021", "E", 10.00, "Euro", 10.00, "Euro", "Cash"),       # unrelated
    ("2022/09/10 11:25", "006", "B", "013", "F", 15000.00, "Euro", 15000.00, "Euro", "ACH"),
]


@pytest.fixture(scope="module")
def case(tmp_path_factory):
    path = tmp_path_factory.mktemp("m") / "t.csv"
    pd.DataFrame([r + (0,) for r in ROWS], columns=HEADER).to_csv(path, index=False)
    df = load(path)
    find = lambda s, r, cur: int(df.index[(df["sender"] == s) & (df["receiver"] == r)
                                         & (df["payment_currency"] == cur)][0])
    alert, conversion = find("011_A", "006_B", "Euro"), find("011_A", "011_A", "Yen")
    X = build(df)
    pack = Evidence(df, X, np.zeros(len(df))).pack(alert, 1, len(df), 0.5)
    return df, X, pack, alert, conversion


def test_conversion_is_in_the_same_minute_group_only(case):
    df, _, pack, alert, conversion = case
    same = [tx["id"] for tx in pack["during"]["same_minute"]["shown"]]
    assert same == [f"T{conversion}"]  # not the alert itself, not the unrelated D -> E payment
    for when in ("before", "after"):
        for g in pack[when].values():
            assert f"T{conversion}" not in [tx["id"] for tx in g["shown"]]
    assert [tx["id"] for tx in pack["before"]["sender_sent"]["shown"]] != []  # 11:23 is still "before"


def test_ai_sees_it_labelled_order_unknown(case):
    *_, pack, alert, conversion = case
    text = investigator.render(pack)
    section = text.split("SAME MINUTE, ORDER UNKNOWN")[1].split("\n\n")[0]
    assert "order relative to the alert unknown" in section
    assert f"T{conversion} |" in section and "1,910,660.64 Yen" in section
    assert "never say one" in investigator.SYSTEM and "same minute" in investigator.SYSTEM


def test_citing_it_is_not_flagged(case):
    *_, pack, alert, conversion = case
    report = investigator.CaseReport(
        summary="s", risk_level="high", recommendation="escalate", typologies=["pass-through"],
        evidence=[{"finding": "converted in the same minute", "transaction_ids": [f"T{conversion}", f"T{alert}"]}],
        mitigating_factors=[], next_steps=[], narrative="n")
    assert investigator.unknown_ids(report, pack) == []


def test_scoring_model_does_not_see_it(case):
    df, X, _, alert, conversion = case
    pre = Preprocessor().fit(X, slice(None))
    num, cat = pre.transform(X)
    graph = TransactionGraph(df, num, cat, k=8)
    for g in graph.gather(torch.tensor([alert])):
        assert conversion not in g["nb"][0][g["valid"][0]].tolist()
    # Its features are the same with or without the conversion in the data.
    without = df.drop(index=conversion).reset_index(drop=True)
    row = int(without.index[(without["sender"] == "011_A") & (without["receiver"] == "006_B")][0])
    pd.testing.assert_series_equal(build(without).iloc[row], X.iloc[alert], check_names=False)
