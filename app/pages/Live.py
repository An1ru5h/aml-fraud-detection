"""Live screen: watch payments arrive, open the cases they form, and decide.

Open it from the review screen's menu:  streamlit run app/review.py
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
import live_ai  # noqa: E402
import live_store as store  # noqa: E402
from ledger import Ledger  # noqa: E402

REPORTS = Path(os.environ.get("REVIEW_REPORTS", ROOT / "reports"))
LEDGER = Path(os.environ.get("REVIEW_LEDGER", ROOT / "data" / "ledger.db"))
FOLDER = REPORTS / "live"
DEMO = os.environ.get("AML_DEMO")        # the small demo that ships with the project
PUBLIC = os.environ.get("AML_PUBLIC")    # that demo on a website: visitors share one replay, so nothing they type is stored
HOURS = ["--hours", os.environ["AML_HOURS"]] if os.environ.get("AML_HOURS") else []
SPEEDS = {"1 minute of payments a second": 60, "5 minutes a second": 300, "20 minutes a second": 1200}
STATES = {"none": "Not started", "starting": "Starting", "loading": "Loading history", "running": "Live",
          "finished": "Finished", "stopped": "Stopped", "lost": "Stopped unexpectedly"}

st.set_page_config(page_title="Live monitoring", layout="wide")
ss = st.session_state
mine = ss.setdefault("my_decisions", []) if PUBLIC else None  # None: decisions go to the file


def money_map(alerts):
    """The case as a Graphviz drawing. The main account is dark; the newest payment is orange."""
    quote = lambda text: '"' + str(text).replace("\\", "").replace('"', "") + '"'
    hub = store.main_account(alerts)
    lines = ["digraph {", 'rankdir=LR; bgcolor="transparent"; nodesep=0.2; ranksep=1.3;',
             'node [shape=box, style="filled,rounded", fillcolor="#e8effd", color="#8a96ab", '
             'fontcolor="#15203a", fontname="sans-serif", fontsize=11];',
             'edge [color="#8a96ab", fontcolor="#8a8a8a", fontname="sans-serif", fontsize=10];',
             f'{quote(hub)} [fillcolor="#1f3a6e", fontcolor="#ffffff"];']
    for a in alerts:
        new = ', color="#d9691e", fontcolor="#d9691e", penwidth=2.5' if a is alerts[-1] else ""
        lines.append(f"{quote(a['from'])} -> {quote(a['to'])} [label={quote(a['paid'])}{new}];")
    return "\n".join(lines + ["}"])


def short(text):
    """2022-09-08 20:42 as 8 Sep 20:42"""
    t = datetime.fromisoformat(text)
    return f"{t.day} {t:%b %H:%M}"


def case_name(case):
    n = len(case["alerts"])
    mark = "" if not case["decision"] else (f" · {len(case['new'])} new since decision" if case["new"] else f" · {case['decision']['decision']}")
    return f"{case['key']} · {n} alert{'' if n == 1 else 's'} · top score {case['top']:.3f}{mark}"


# ---------- start and stop ----------
now = store.status(FOLDER)
st.title("Live monitoring")
st.caption("A real-time simulation: IBM's synthetic payments, replayed as if they were happening now."
           + (" This is a small sample picked around alerts, so alerts are far more common here than in the full data." if DEMO else ""))
active = now["state"] in store.ACTIVE
a, b, _ = st.columns([2, 1, 3], vertical_alignment="bottom")
speed = a.selectbox("Speed", list(SPEEDS), index=1, disabled=active)
if active and PUBLIC:
    b.caption("Everyone here is watching the same replay.")
elif active:
    if b.button("Stop", width="stretch"):
        store.stop(FOLDER)
        st.toast("Stopping")
elif b.button("Start", type="primary", width="stretch"):
    missing = [f for f in (LEDGER, REPORTS / "gnn_model.pt") if not f.exists()]
    if missing or not any((REPORTS / f"{n}_live.json").exists() for n in ("team", "gnn")):
        st.error("The live engine is not set up yet. Follow Live scoring in README.md first.")
        st.stop()
    store.start(FOLDER, SPEEDS[speed], ["--reports", str(REPORTS), "--ledger", str(LEDGER), *HOURS])
    ss.pop("open_case", None)
    st.rerun()
if now["state"] == "none":
    st.info("Press Start. The first " + ("20 seconds are" if DEMO else "minute is") + " spent loading two days of history, then payments begin to arrive.")
    st.stop()


def pick():
    ss["open_case"] = ss["case_box"]


# ---------- what changes every second or so ----------
@st.fragment(run_every=1.5 if active else None)
def monitor():
    s = store.status(FOLDER)
    if s["state"] != now["state"]:  # started, finished or stopped: redraw the whole page
        st.rerun()
    if s["state"] == "lost":
        log = FOLDER / "log.txt"
        st.error("The replay stopped unexpectedly. The last lines it wrote are below.")
        st.code("\n".join(log.read_text(encoding="utf-8").splitlines()[-12:]) if log.exists() else "No log.", language=None)
    if s["state"] in ("starting", "loading"):
        st.info("Loading two days of history, so the model knows what each account did before. This takes about " + ("20 seconds." if DEMO else "a minute.")
                + (f" Now at {s['time']}." if "time" in s else ""))
        return
    cases = store.cases(FOLDER, s.get("run"), mine)
    m = st.columns([1.1, 1.7, 1.5, 0.9, 0.9])
    m[0].metric("Status", STATES[s["state"]])
    m[1].metric("Replay time", short(s["time"]) if "time" in s else "-")
    m[2].metric("Payments checked", f"{s.get('scored', 0):,}")
    m[3].metric("Alerts", f"{sum(len(c['alerts']) for c in cases):,}")
    m[4].metric("Cases", f"{len(cases):,}")

    left, right = st.columns(2, gap="large")
    with left:
        st.markdown("#### Newest alerts")
        newest = sorted((x for c in cases for x in c["alerts"]), key=lambda x: (x["time"], x["id"]), reverse=True)[:8]
        if newest:
            st.dataframe(pd.DataFrame([{"time": short(x["time"]), "paid": x["paid"], "score": f"{x['model_score']:.3f}",
                                        "alert": x["id"]} for x in newest]), hide_index=True, width="stretch")
        else:
            st.write("No alerts yet.")
        st.markdown("#### Payments arriving")
        st.dataframe(pd.DataFrame([{"time": short(x["time"]), "paid": x["paid"], "type": x["format"], "score": f"{x['model_score']:.3f}"}
                                   for x in s.get("recent", [])[:8]]), hide_index=True, width="stretch")
        st.caption(f"A small sample; every payment is scored, by the {s.get('model') or 'model'}. A score of {s.get('threshold', 0):.3f} or more raises an alert. "
                   "It ranks payments; it is not the chance of laundering.")
    with right:
        if not cases:
            st.markdown("#### Case")
            st.write("The first case opens here.")
            return
        case = store.find(cases, ss.get("open_case")) or cases[0]
        ss["open_case"] = case["key"]
        ids = {c["key"]: c for c in cases}
        ss["case_box"] = case["key"]
        st.selectbox("Case, newest activity first", list(ids), key="case_box", format_func=lambda k: case_name(ids[k]), on_change=pick)
        if st.button("Open the biggest case"):
            ss["open_case"] = max(cases, key=lambda c: (len(c["alerts"]), c["top"]))["key"]
            st.rerun()
        st.markdown("#### Summary")
        st.markdown("\n".join(f"- {line}" for line in store.facts(case["alerts"])))
        st.caption("Worked out from the alerts by code. An alert is a lead, not proof.")
        st.markdown("#### Money map")
        st.graphviz_chart(money_map(case["alerts"]), width="content" if len(case["alerts"]) < 4 else "stretch")
        st.caption("Dark box: the main account. Orange arrow: the newest payment.")
        if ss.get("drawn") != (case["key"], len(case["alerts"])):  # the parts below show this case too
            ss["drawn"] = (case["key"], len(case["alerts"]))
            st.rerun()


def test_cases_left():
    """How many cases the version B test still needs. It uses the same free Groq limit."""
    ids = REPORTS / "eval_ids.txt"
    if DEMO or not ids.exists():
        return 0
    return sum(not (REPORTS / "cases_b" / f"{i}.json").exists() for i in ids.read_text().split())


def show_report(job, case):
    r = job["result"]["report"]
    new = len(case["alerts"]) - len(job["alerts"])
    a, b = st.columns(2)
    a.metric("AI recommendation", {"needs_more_information": "More information"}.get(r["recommendation"], r["recommendation"].capitalize()))
    b.metric("AI risk level", r["risk_level"].capitalize())
    st.caption(f"A draft by {job['result']['model']} on {job['alert']}, the highest-scoring alert, using only what had happened by "
               f"{job['as_of']}. Check it; the decision is yours.")
    if new > 0:
        st.warning(f"{new} alert{'s have' if new > 1 else ' has'} joined this case since the AI looked.")
    left = job["result"]["self_check"]["final"]
    if left["unknown_ids"] or left["unknown_amounts"]:
        st.warning("The AI was never shown these, so don't rely on them: " + ", ".join(left["unknown_ids"] + left["unknown_amounts"]))
    else:
        st.caption("Code check: every payment id and amount in the report was in the evidence.")
    st.write(r["summary"].replace("$", "\\$"))
    c, d = st.columns(2)
    c.markdown("**Findings**\n" + "\n".join(f"- {f['finding']} ({', '.join(f['transaction_ids']) or 'no payment cited'})" for f in r["evidence"]).replace("$", "\\$"))
    d.markdown("**Against**\n" + "\n".join(f"- {m}" for m in r["mitigating_factors"] or ["None given."]).replace("$", "\\$"))
    d.markdown("**Next steps**\n" + "\n".join(f"- {m}" for m in r["next_steps"]).replace("$", "\\$"))
    with st.expander(f"What the AI looked up ({len(job['result']['lookups'])})"):
        for x in job["result"]["lookups"]:
            st.markdown(f"**{x['name'].replace('_', ' ')}** `{x['arguments']}`")
            st.code(x["result"], language=None, wrap_lines=True)


@st.fragment(run_every=2)
def ai_findings(case):
    name = live_ai.job_name(now.get("run"), case)
    job = live_ai.read(FOLDER, name)
    if PUBLIC:
        st.info("The AI investigator is switched off on this public demo. It works when you run the project yourself; the README shows how.")
        return
    if job and job["state"] in live_ai.WORKING:
        done = (job.get("progress") or {}).get("lookups", [])
        st.info(f"The AI is investigating. Lookups so far: {len(done)}. This can take a few minutes on Groq's free plan.")
        for x in done:
            st.caption(f"Looked up: {x['name'].replace('_', ' ')}")
        return
    if job and job["state"] == "done":
        show_report(job, case)
    elif job:
        st.warning(job["message"])
    if not live_ai.groq_key():
        st.info("To use the AI, save a free Groq API key as GROQ_API_KEY. The README shows how.")
        return
    left = test_cases_left()
    if left:
        st.caption(f"The version B test still has {left} cases to do and uses the same free Groq limit. Using the AI here slows that test down.")
        if not st.checkbox("Use the AI here anyway"):
            return
    again = job and job["state"] == "done"
    if st.button("Investigate again" if again else "Carry on" if job else "Investigate with AI", type="secondary" if again else "primary"):
        try:
            live_ai.start(FOLDER, LEDGER, store.status(FOLDER), case)
        except ValueError as e:
            st.error(str(e).capitalize() + ".")
        st.rerun(scope="fragment")


monitor()
if now["state"] in ("starting", "loading"):
    st.stop()

# ---------- the open case: timeline, AI, decision ----------
all_cases = store.cases(FOLDER, now.get("run"), mine)
case = store.find(all_cases, ss.get("open_case"))
if case:
    st.divider()
    st.subheader(f"Case {case['key']}")
    st.markdown("#### Timeline")
    st.dataframe(pd.DataFrame([{"time": x["time"], "alert": x["id"], "from": x["from"], "to": x["to"], "paid": x["paid"],
                                "type": x["format"], "score": f"{x['model_score']:.3f}"} for x in case["alerts"]]),
                 hide_index=True, width="stretch")
    hub = store.main_account(case["alerts"])
    if LEDGER.exists() and now.get("time"):
        with st.expander(f"Everything {hub} did up to now"):
            seen = Ledger(LEDGER).activity(hub, end=now["time"], limit=100)
            st.dataframe(pd.DataFrame(seen["shown"])[["time", "id", "from", "to", "paid", "format"]], hide_index=True, width="stretch")
            st.caption(f"Showing {len(seen['shown'])} of {seen['total']}, oldest first. Payments after the replay time are never shown.")
    st.markdown("#### AI findings")
    ai_findings(case)

    st.markdown("#### Your decision")
    if case["decision"]:
        d = case["decision"]
        st.markdown(f"**{d['decision']}** by {d['reviewer']}. Reason: {d['reason']}")
        if case["new"]:
            st.warning(f"{len(case['new'])} new alert{'s' if len(case['new']) > 1 else ''} joined this case after that decision. Look again.")
    with st.form("decision"):
        reviewer = st.text_input("Your name", key="live_reviewer")
        reason = st.text_area("Reason (required)", key=f"live_reason_{case['key']}")
        choice = st.radio("Decision", store.DECISIONS, index=None, horizontal=True, key=f"live_choice_{case['key']}")
        st.caption(f"This covers the {len(case['alerts'])} alert{'s' if len(case['alerts']) > 1 else ''} in the timeline above.")
        if st.form_submit_button("Save decision", type="primary"):
            try:
                if choice is None:
                    raise ValueError("choose a decision first")
                # Only the alerts that were on screen: one may have arrived since the page was drawn.
                seen_ids = ss.get("on_screen", {}).get(case["key"]) or [x["id"] for x in case["alerts"]]
                store.decide(FOLDER, now.get("run"), {"alerts": [x for x in case["alerts"] if x["id"] in seen_ids]}, choice, reviewer, reason, mine)
            except ValueError as e:
                st.error(str(e).capitalize() + ".")
            else:
                st.toast("Decision saved")
                st.rerun()
    ss["on_screen"] = {case["key"]: [x["id"] for x in case["alerts"]]}

# ---------- type in a payment ----------
st.divider()
st.subheader("Try your own payment")
if now["state"] != "running":
    st.caption("Start the replay to use this.")
    st.stop()
setup = json.loads(next(p for p in (REPORTS / "team_live.json", REPORTS / "gnn_live.json") if p.exists()).read_text())
with st.form("try"):
    c1, c2, c3 = st.columns(3)
    sender = c1.text_input("From (bank_account)", "001_MYACCOUNT")
    receiver = c1.text_input("To (bank_account)", "002_FRIEND")
    amount = c2.number_input("Amount", min_value=0.01, value=9500.0, step=100.0)
    currency = c2.selectbox("Currency", setup["vocab"]["payment_currency"],
                            index=list(setup["vocab"]["payment_currency"]).index("US Dollar") if "US Dollar" in setup["vocab"]["payment_currency"] else 0)
    kind = c3.selectbox("Payment type", setup["vocab"]["payment_format"])
    if st.form_submit_button("Score it"):
        try:
            got = store.try_payment(FOLDER, {"sender": sender.strip(), "receiver": receiver.strip(), "paid": amount, "paid_currency": currency,
                                             "received": amount, "received_currency": currency, "format": kind})
        except ValueError as e:
            st.error(str(e).capitalize() + ".")
        else:
            text = f"Score {got['score']:.3f} at {got['time']}. The cut-off is {got['threshold']:.3f}, so this "
            (st.warning if got["alert"] else st.success)(text + ("would raise an alert." if got["alert"] else "would not raise an alert."))
st.caption("It is scored as if it arrived now, but it isn't added to the replay. Use an account from an alert to see how history changes the score.")
