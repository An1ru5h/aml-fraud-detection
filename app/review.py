"""Review screen: a person reads each AI-drafted case and approves or rejects it.

Run:  streamlit run app/review.py
"""
import os
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from review_store import decide, load_cases, load_evidence, summary  # noqa: E402

CASES = Path(os.environ.get("REVIEW_CASES", ROOT / "reports" / "cases"))
ALERTS = Path(os.environ.get("REVIEW_ALERTS", ROOT / "reports" / "alerts.json"))
STATUS_LABEL = {"pending_review": "Pending", "approved": "Approved", "rejected": "Rejected"}
GROUPS = [
    ("before", "sender_sent", "Sender paid out (24h before)"),
    ("before", "sender_received", "Sender received (24h before)"),
    ("before", "receiver_sent", "Receiver paid out (24h before)"),
    ("before", "receiver_received", "Receiver received (24h before)"),
    ("during", "same_minute", "Same minute, order unknown"),
    ("after", "receiver_sent", "Receiver paid out (24h after)"),
    ("after", "sender_sent", "Sender paid out (24h after)"),
]

st.set_page_config(page_title="AML case review", layout="wide")


@st.cache_data
def evidence_by_id(path, mtime):
    return load_evidence(path)


def tx_table(transactions, cited):
    df = pd.DataFrame(transactions)
    if df.empty:
        return df
    cols = [c for c in ("id", "time", "from", "to", "paid", "received", "format", "model_score") if c in df]
    df = df[cols]
    # Dark text on the highlight, so it reads in both light and dark themes.
    style = "background-color: #ffe08a; color: #1f1f1f; font-weight: 600"
    highlight = lambda row: [style if row["id"] in cited else ""] * len(row)
    return df.style.apply(highlight, axis=1).format({"model_score": "{:.3f}"})


# ---------- load ----------
evidence = evidence_by_id(str(ALERTS), ALERTS.stat().st_mtime if ALERTS.exists() else 0)
cases = load_cases(CASES, evidence) if CASES.exists() else []

st.title("AML case review")
if not cases:
    st.info("No cases to review yet. Draft some first:\n\n"
            "1. `python src/alerts.py data/HI-Small_Trans.csv`\n"
            "2. `python src/investigator.py --limit 5`")
    st.stop()

# ---------- sidebar: reviewer and queue ----------
with st.sidebar:
    reviewer = st.text_input("Your name", key="reviewer")
    counts = summary(cases)
    c1, c2, c3 = st.columns(3)
    c1.metric("Pending", counts["pending_review"])
    c2.metric("Approved", counts["approved"])
    c3.metric("Rejected", counts["rejected"])
    show = st.radio("Show", ["Pending", "Approved", "Rejected", "All"], horizontal=True)
    recs = st.multiselect("AI recommendation", ["escalate", "needs_more_information", "close"],
                          default=["escalate", "needs_more_information", "close"])

    queue = [c for c in cases
             if (show == "All" or STATUS_LABEL[c.get("status", "pending_review")] == show)
             and c["report"]["recommendation"] in recs]
    if not queue:
        st.write("Nothing here.")
        st.stop()
    ids = [c["alert_id"] for c in queue]
    if "go_to" in st.session_state:  # set after a decision, applied before the list is drawn
        st.session_state["selected"] = st.session_state.pop("go_to")
    if st.session_state.get("selected") not in ids:
        st.session_state["selected"] = ids[0]

    def label(alert_id):
        c = next(c for c in queue if c["alert_id"] == alert_id)
        score = (c["evidence"] or {}).get("model", {}).get("score")
        s = f" · score {score:.3f}" if score is not None else ""
        return f"{alert_id} · {c['report']['recommendation']} · {c['report']['risk_level']}{s}"

    st.radio("Cases, highest score first", ids, key="selected", format_func=label)

case = next(c for c in queue if c["alert_id"] == st.session_state["selected"])
report, ev = case["report"], case["evidence"]
cited = {i for f in report["evidence"] for i in f["transaction_ids"]}

# ---------- the case ----------
st.subheader(f"Case {case['alert_id']} · {STATUS_LABEL[case.get('status', 'pending_review')]}")
if ev:
    tx = ev["transaction"]
    received = f" → received {tx['received']}" if "received" in tx else ""
    st.markdown(f"**{tx['time']}** · `{tx['from']}` → `{tx['to']}` · **{tx['paid']}**{received} · {tx['format']}")
m1, m2, m3, m4 = st.columns(4)
if ev:
    m1.metric("Model score", f"{ev['model']['score']:.3f}")
    m2.metric("Rank", f"{ev['model']['rank']:,} of {ev['model']['out_of']:,}")
m3.metric("AI recommendation", report["recommendation"].replace("_", " "))
m4.metric("AI risk level", report["risk_level"])
st.caption(f"Drafted by {case.get('model', 'AI')} on {case.get('created', '?')}. "
           "This is a draft for you to check, not a decision.")

if case.get("unknown_ids"):
    st.warning("The report cites transactions that are not in the evidence, so those claims "
               f"cannot be checked: {', '.join(case['unknown_ids'])}")

st.markdown("#### Summary")
st.write(report["summary"])
if report["typologies"]:
    st.markdown("**Patterns:** " + ", ".join(f"`{t}`" for t in report["typologies"]))

left, right = st.columns(2)
with left:
    st.markdown("#### Findings")
    for f in report["evidence"]:
        ids_text = ", ".join(f"`{i}`" for i in f["transaction_ids"]) or "no transactions cited"
        st.markdown(f"- {f['finding']}  \n  {ids_text}")
with right:
    st.markdown("#### Against")
    for m in report["mitigating_factors"] or ["None given."]:
        st.markdown(f"- {m}")
    st.markdown("#### Next steps")
    for s in report["next_steps"]:
        st.markdown(f"- {s}")

if ev:
    st.markdown("#### Evidence")
    st.caption("Highlighted rows are the transactions the report cites. The model only saw the 24 hours "
               "before. Times only go to the minute, so the order of same-minute transactions is unknown.")
    groups = [g for g in GROUPS if g[1] in ev.get(g[0], {})]  # older packs lack some groups
    tabs = st.tabs([f"{title} ({ev[when][group]['total']})" for when, group, title in groups] + ["Features"])
    for tab, (when, group, title) in zip(tabs, groups):
        with tab:
            g = ev[when][group]
            if g["shown"]:
                st.dataframe(tx_table(g["shown"], cited), hide_index=True, width="stretch")
                if g["total"] > len(g["shown"]):
                    st.caption(f"Showing {len(g['shown'])} of {g['total']}.")
            else:
                st.write("None.")
    with tabs[-1]:
        st.dataframe(pd.DataFrame(ev["features"].items(), columns=["feature", "value"]).astype(str),
                     hide_index=True)

# ---------- decision ----------
st.markdown("#### Draft narrative")
narrative = st.text_area("Edit before approving if needed", report["narrative"], height=180,
                         key=f"narrative_{case['alert_id']}")

for h in case.get("history", []):
    st.caption(f"{h['at']}: {h['reviewer']} {h['decision']} it. Reason: {h['reason']}"
               + (" (narrative edited)" if "edited_narrative" in h else ""))

with st.form(f"decision_{case['alert_id']}", clear_on_submit=True):
    reason = st.text_area("Reason for your decision (required)")
    a, r = st.columns(2)
    approve = a.form_submit_button("Approve", type="primary", width="stretch")
    reject = r.form_submit_button("Reject", width="stretch")
    if approve or reject:
        try:
            decide(CASES, case["alert_id"], "approved" if approve else "rejected",
                   reviewer or "", reason, narrative)
        except ValueError as e:
            st.error(str(e).capitalize() + ".")
        else:
            later = ids[ids.index(case["alert_id"]) + 1:] or [i for i in ids if i != case["alert_id"]]
            if later:
                st.session_state["go_to"] = later[0]
            st.toast(f"{case['alert_id']} {'approved' if approve else 'rejected'}")
            st.rerun()
