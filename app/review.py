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
from review_store import (alert_status, decide_group, group_cases, load_cases, load_evidence,  # noqa: E402
                          summary)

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


def money_map(transactions, chosen):
    """The linked alerts as a Graphviz drawing: accounts are boxes, payments are arrows."""
    quote = lambda text: '"' + str(text).replace("\\", "").replace('"', "") + '"'
    lines = ["digraph {", 'rankdir=LR; bgcolor="transparent"; nodesep=0.25; ranksep=1.1;',
             'node [shape=box, style="filled,rounded", fillcolor="#e8effd", color="#8a96ab", '
             'fontcolor="#15203a", fontname="sans-serif", fontsize=11];',
             'edge [color="#8a96ab", fontcolor="#8a8a8a", fontname="sans-serif", fontsize=10];']
    for t in transactions:
        style = ', color="#d9691e", fontcolor="#d9691e", penwidth=2.5' if t["id"] == chosen else ""
        lines.append(f"{quote(t['from'])} -> {quote(t['to'])} [label={quote(t['paid'])}{style}];")
    return "\n".join(lines + ["}"])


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
all_cases = group_cases(cases, evidence)
statuses = alert_status(CASES, cases)

with st.sidebar:
    reviewer = st.text_input("Your name", key="reviewer")
    counts = summary(all_cases)
    c1, c2, c3 = st.columns(3)
    c1.metric("Pending", counts["pending_review"])
    c2.metric("Approved", counts["approved"])
    c3.metric("Rejected", counts["rejected"])
    show = st.radio("Show", ["Pending", "Approved", "Rejected", "All"], horizontal=True)
    recs = st.multiselect("AI recommendation", ["escalate", "needs_more_information", "close"],
                          default=["escalate", "needs_more_information", "close"])

    queue = [g for g in all_cases if (show == "All" or STATUS_LABEL[g["status"]] == show)
             and any(c["report"]["recommendation"] in recs for c in g["reports"])]
    if not queue:
        st.write("Nothing here.")
        st.stop()
    keys = [g["key"] for g in queue]
    if "go_to" in st.session_state:  # set after a decision, applied before the lists are drawn
        st.session_state["group"], st.session_state["selected"] = st.session_state.pop("go_to")
    if st.session_state.get("group") not in keys:
        st.session_state["group"] = keys[0]

    def label(key):
        g = next(g for g in queue if g["key"] == key)
        top = g["reports"][0]
        score = (top["evidence"] or {}).get("model", {}).get("score")
        parts = [top["alert_id"], f"{len(g['alerts'])} linked alerts" if len(g["alerts"]) > 1 else "1 alert",
                 top["report"]["recommendation"].replace("_", " ")]
        return " · ".join(parts + ([f"score {score:.3f}"] if score is not None else []))

    st.radio("Cases, highest score first", keys, key="group", format_func=label)
    st.caption("Alerts that share an account within 24 hours are shown as one case.")

linked = next(g for g in queue if g["key"] == st.session_state["group"])
by_id = {c["alert_id"]: c for c in linked["reports"]}
if st.session_state.get("selected") not in by_id:
    waiting = [i for i, c in by_id.items() if c.get("status", "pending_review") == "pending_review"]
    st.session_state["selected"] = (waiting or list(by_id))[0]

# ---------- the linked alerts ----------
if len(linked["alerts"]) > 1:
    st.subheader(f"{len(linked['alerts'])} linked alerts")
    st.caption("They are linked because they share an account within 24 hours. That is a lead, not proof: "
               "an ordinary payment can be linked by chance, so check each one.")
    with st.expander("Show how the money moved", expanded=True):
        st.graphviz_chart(money_map([evidence[a]["transaction"] for a in linked["alerts"]],
                                    st.session_state["selected"]), width="stretch")
        st.caption("The orange arrow is the alert in the report below.")
        st.dataframe(pd.DataFrame([{
            "alert": a, **{k: evidence[a]["transaction"][k] for k in ("time", "from", "to", "paid")},
            "model score": f"{evidence[a]['model']['score']:.3f}", "report": "yes" if a in by_id else "no",
            "decision": STATUS_LABEL[statuses.get(a, "pending_review")]} for a in linked["alerts"]]),
            hide_index=True, width="stretch")
if len(by_id) > 1:
    st.radio("Report to read", list(by_id), key="selected", horizontal=True,
             format_func=lambda i: f"{i} ({STATUS_LABEL[statuses.get(i, 'pending_review')]})")

case = by_id[st.session_state["selected"]]
report, ev = case["report"], case["evidence"]
cited = {i for f in report["evidence"] for i in f["transaction_ids"]}

# ---------- the case ----------
st.subheader(f"Report on {case['alert_id']} · {STATUS_LABEL[case.get('status', 'pending_review')]}")
if ev:
    tx = ev["transaction"]
    received = f" → received {tx['received']}" if "received" in tx else ""
    st.markdown(f"**{tx['time']}** · `{tx['from']}` → `{tx['to']}` · **{tx['paid']}**{received} · {tx['format']}")
m1, m2, m3, m4 = st.columns(4)
if ev:
    m1.metric("Model score", f"{ev['model']['score']:.3f}")
    m2.metric("Rank", f"{ev['model']['rank']:,} of {ev['model']['out_of']:,}")
m3.metric("AI recommendation", {"needs_more_information": "more info"}.get(report["recommendation"], report["recommendation"]))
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

if case.get("lookups"):
    with st.expander(f"What the AI looked up ({len(case['lookups'])})"):
        for c in case["lookups"]:
            st.markdown(f"**{c['name'].replace('_', ' ')}** `{c['arguments']}`")
            st.code(c["result"], language=None, wrap_lines=True)

# ---------- decision ----------
st.markdown("#### Draft narrative")
narrative = st.text_area("Edit before approving if needed", report["narrative"], height=180,
                         key=f"narrative_{case['alert_id']}")

for h in case.get("history", []):
    st.caption(f"{h['at']}: {h['reviewer']} {h['decision']} it. Reason: {h['reason']}"
               + (" (narrative edited)" if "edited_narrative" in h else ""))

CHECKS = ["I checked each claim against the evidence", "The report doesn't say anyone is guilty"]
with st.form(f"decision_{case['alert_id']}"):
    # Only alerts still waiting can be added, so an earlier decision is never changed by accident.
    others = [a for a in linked["alerts"] if a != case["alert_id"]
              and statuses.get(a, "pending_review") == "pending_review"]
    also = st.multiselect("Other linked alerts an approval also covers", others,
                          default=[a for a in others if a in cited],
                          help="The ones this report cites are already chosen. Add or remove any. Rejecting covers only this report.") if others else []
    st.markdown("**Before you approve**")
    ticked = [st.checkbox(text, key=f"check{n}_{case['alert_id']}") for n, text in enumerate(CHECKS)]
    reason = st.text_area("Reason for your decision (required)", key=f"reason_{case['alert_id']}")
    a, r = st.columns(2)
    approve = a.form_submit_button("Approve", type="primary", width="stretch")
    reject = r.form_submit_button("Reject", width="stretch")
    if approve or reject:
        try:
            if approve and not all(ticked):
                raise ValueError("tick both checks before you approve")
            decide_group(CASES, case["alert_id"], also if approve else [], "approved" if approve else "rejected",
                         reviewer or "", reason, narrative, CHECKS if approve else None)
        except ValueError as e:
            st.error(str(e).capitalize() + ".")
        else:
            # Next: another undecided report in this case, then the next case.
            done = {case["alert_id"], *(also if approve else [])}
            here = [c["alert_id"] for c in linked["reports"] if c["alert_id"] not in done
                    and c.get("status", "pending_review") == "pending_review"]
            later = keys[keys.index(linked["key"]) + 1:] + keys[: keys.index(linked["key"])]
            if here:
                st.session_state["go_to"] = (linked["key"], here[0])
            elif later:
                st.session_state["go_to"] = (later[0], None)
            word = "approved" if approve else "rejected"
            st.toast(f"{case['alert_id']} {word}" + (f" with {len(also)} linked alerts" if also and approve else ""))
            st.rerun()
