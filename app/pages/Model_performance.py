"""Model performance: how well the models and the AI investigator do. Uses the true answers."""
import os
import sys
from pathlib import Path

import altair as alt
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
import results  # noqa: E402

REPORTS = Path(os.environ.get("REVIEW_REPORTS", ROOT / "reports"))
COLORS = {"Graph model": "#257de0", "XGBoost": "#f47230"}

st.set_page_config(page_title="Model performance", layout="wide")
needed = ["gnn.json", "alerts.json", "alert_labels.json", "baseline_analysis.json"]
missing = [n for n in needed if not (REPORTS / n).exists()]
if missing:
    st.title("Model performance")
    st.info("These results are missing: " + ", ".join(missing) + ". The README shows how to make them.")
    st.stop()

m = results.models(REPORTS).set_index("model")
if len(m) < 2:
    st.title("Model performance")
    st.info("Run train_baseline.py and then train_gnn.py on the same file, so the two models can be compared.")
    st.stop()
table = results.alerts(REPORTS)
types = results.payment_types(REPORTS, table)
new, old = m.loc["Graph model"], m.loc["XGBoost"]

fewer = 1 - new["false_alarms"] / old["false_alarms"]
st.title(f"The graph model raises {abs(fewer):.0%} {'fewer' if fewer >= 0 else 'more'} false alarms")
st.caption("Tested on IBM's synthetic data, on transactions newer than any the models learned from. "
           "Arrows compare the graph model with the first model, XGBoost.")

c = st.columns(4)
c[0].metric("Alerts raised", f"{new['alerts']:,.0f}", f"{new['alerts'] - old['alerts']:+,.0f}", delta_color="off")
c[1].metric("Alerts that were right", f"{new['precision']:.0%}", f"{(new['precision'] - old['precision']) * 100:+.0f} points")
c[2].metric("Laundering caught", f"{new['recall']:.0%}", f"{(new['recall'] - old['recall']) * 100:+.0f} points")
c[3].metric("Laundering missed", f"{new['missed']:,.0f}", f"{new['missed'] - old['missed']:+,.0f}", delta_color="inverse")

left, right = st.columns(2, gap="large")
with left:
    st.markdown("#### How many alerts should the team read?")
    st.caption("Share that are laundering when the riskiest are read first")
    b = results.review_budget(REPORTS)
    b["read"] = b["alerts_read"].map(lambda k: f"Top {k:,}")
    order = [f"Top {k:,}" for k in sorted(b["alerts_read"].unique())]
    x = alt.X("read:N", sort=order, title=None, axis=alt.Axis(labelAngle=0, ticks=False))
    base = alt.Chart(b).encode(
        x=x, xOffset=alt.XOffset("model:N", sort=list(COLORS)),
        y=alt.Y("share_right:Q", title=None, scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format="%", tickCount=5, domain=False)),
        tooltip=[alt.Tooltip("model", title="Model"), alt.Tooltip("read", title="Alerts read"),
                 alt.Tooltip("share_right", title="Right", format=".1%")])
    bars = base.mark_bar(size=26, cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
        color=alt.Color("model:N", scale=alt.Scale(domain=list(COLORS), range=list(COLORS.values())),
                        legend=alt.Legend(title=None, orient="top")))
    text = base.mark_text(dy=-8, fontSize=12, color="#808080").encode(text=alt.Text("share_right:Q", format=".0%"))
    st.altair_chart((bars + text).properties(height=300), width="stretch")
with right:
    st.markdown("#### What it catches, by payment type")
    caught_by = types[types["caught"] > 0]["payment_type"].tolist()
    others = types[~types["payment_type"].isin(caught_by)]["laundering"].sum()
    st.caption(f"It only catches laundering sent by {' and '.join(caught_by) or 'no payment type'}, and misses all "
               f"{others:,} other cases" if others else "Caught and missed laundering")
    st.dataframe(types.assign(share_caught=types["share_caught"].map(lambda v: "none to catch" if v != v or v is None else f"{v:.0%}"))
                 [["payment_type", "laundering", "caught", "missed", "share_caught"]]
                 .rename(columns={"payment_type": "payment type", "share_caught": "share caught"}),
                 hide_index=True, width="stretch")

st.markdown("#### Fewer cases to open")
cases = table["case_id"].nunique()
st.write(f"Linking alerts that share an account within 24 hours turns **{len(table):,} alerts into {cases:,} cases**.")

st.markdown("#### The AI investigator")
A, B = REPORTS / "cases", REPORTS / "cases_b"
done_a, done_b = ({f.stem for f in d.glob("T*.json")} if d.exists() else set() for d in (A, B))
if not done_a:
    st.write("No reports yet.")
elif done_a - done_b:
    st.write(f"Version B has finished {len(done_a & done_b)} of {len(done_a)} test cases. "
             "The comparison appears when it has done them all, because a part of the list is not a fair sample.")
else:
    import json

    from compare_versions import load, score
    packs = {p["alert_id"]: p for p in json.loads((REPORTS / "alerts.json").read_text())}
    labels = json.loads((REPORTS / "alert_labels.json").read_text())
    a, b = ({i: c for i, c in load(d).items() if i in done_a} for d in (A, B))
    sa, sb = score(a, labels, packs), score(b, labels, packs)
    rows = [("Clear answer, and right", "clear_and_right"), ("Clear answer, but wrong", "clear_and_wrong"),
            ("Undecided", "undecided"), ("Reports with ids or amounts it was never shown", "reports_with_unknown_ids_or_amounts")]
    st.dataframe([{"": title, "A: reads one evidence pack": sa[k], "B: looks things up": sb[k]} for title, k in rows],
                 hide_index=True, width="stretch")
    st.caption(f"{len(done_a)} cases. That is a small test, so a difference of one or two can be luck.")
