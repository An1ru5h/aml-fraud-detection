"""Version B: the AI looks things up for itself before it writes the report, then code checks it.

Usage: python src/agent.py --ids reports/eval_ids.txt --limit 1      (try one case first)
       python src/agent.py --ids reports/eval_ids.txt --limit 24
Needs GROQ_API_KEY, reports/alerts.json (alerts.py) and data/ledger.db (ledger.py).

Version A (investigator.py) reads one evidence pack and writes one report. Version B starts from
the same pack, the same instructions, the same report format and the same AI model, and adds:
  1. Investigate: the AI chooses lookups in the ledger, up to --max-lookups.
  2. Draft: it writes the report from the evidence and what it found.
  3. Self-check: code looks for ids and amounts it was never shown, and it gets one chance to fix them.

Every lookup only reads, the true labels cannot be reached, and a person still decides each case.
Progress is saved after every step, so a run stopped by the free quota carries on where it was.
"""
import argparse
import json
import os
import re
import time
import urllib.error
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import ValidationError

from groups import group_alerts
from investigator import (GROQ_URL, MODELS, ROOT, SCHEMA, SYSTEM, CaseReport, QuotaExceeded, _post_json,
                          _post_with_retries, render)
from ledger import AMOUNT, DB, TIME, TX_ID, Ledger

CHARS_PER_TOKEN = 2.4   # measured on version A's prompts: ids and amounts use many tokens
RESULT_CHARS = 1300     # longest result of one lookup
# "$190 k" or "€67.99 M": can't be matched to the evidence, and hides which transactions are meant
ROUNDED = re.compile(r"[$€£¥]?\s?\d[\d,.]*\s?(?:k|m|bn|thousand|million|billion)\b", re.I)
LONG_WAIT = 120         # seconds; a longer wait means the daily quota is used up

INVESTIGATE = """

Before you write the report you can look further into the bank's records with the tools. You have \
at most {n} lookups, so choose the ones most likely to change your mind. Look for innocent \
explanations as hard as for guilty ones. Do not repeat what the evidence already shows. When you \
have enough, reply without a tool call, with a few short notes on what you learned. Do not write \
the report yet."""

REPORT = """

You have also looked further into the bank's records. What you found is listed after the evidence \
and counts as evidence: you may cite its transaction ids. Write amounts exactly as shown, never \
rounded, and say which period a total covers. All you know about these accounts is their \
transactions: do not say what kind of customer or business they are, or what is usual for them, \
unless the transactions you cite show it."""


def _tool(name, description, **properties):
    required = [k for k, v in properties.items() if not v.pop("optional", False)]
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


ACCOUNT = {"type": "string", "description": "bank_account, like 0011128_8045F4500"}
TOOLS = [
    _tool("related_alerts", "Other alerts linked to this one through a shared account within 24 hours."),
    _tool("account_summary", "Who an account pays and is paid by over the whole period: totals, regular and "
          "largest payments, and how many payers have paid no one else.", account=dict(ACCOUNT)),
    _tool("account_activity", "An account's transactions between two times, oldest first.", account=dict(ACCOUNT),
          start={"type": "string", "description": "like 2022-09-09 08:30", "optional": True},
          end={"type": "string", "description": "like 2022-09-10 08:30", "optional": True},
          direction={"type": "string", "enum": ["out", "in", "both"], "optional": True}),
    _tool("trace_money", "Follow money on from a transaction, or back to where it may have come from. Links "
          "are by timing and amount: leads, not proof.", transaction_id={"type": "string"},
          direction={"type": "string", "enum": ["forward", "backward"]},
          hours={"type": "integer", "description": "longest wait at each account, 1 to 168", "optional": True}),
]


# ---------- lookups, written as compact text ----------
def _tx(t):
    got = f" | received {t['received']}" if "received" in t else ""
    return f"{t['id']} | {t['time']} | {t['from']} -> {t['to']} | paid {t['paid']}{got} | {t['format']}"


def _clip(lines, limit=RESULT_CHARS):
    """Whole lines only, so an id or amount is never cut in half."""
    out, size = [], 0
    for i, line in enumerate(lines):
        if size + len(line) > limit and i:
            return "\n".join(out + [f"({len(lines) - i} more lines not shown)"])
        out.append(line)
        size += len(line) + 1
    return "\n".join(out)


class Lookups:
    def __init__(self, ledger, packs):
        self.ledger = ledger
        self.packs = {p["alert_id"]: p for p in packs}
        self.group_of = {a: g for g in group_alerts(packs) for a in g}

    def run(self, alert_id, name, args):
        try:
            if name == "related_alerts":
                return self._related(alert_id)
            if name == "account_summary":
                return self._summary(str(args["account"]), alert_id)
            if name == "account_activity":
                r = self.ledger.activity(str(args["account"]), args.get("start"), args.get("end"),
                                         args.get("direction") or "both", 30)
                return _clip([f"{r['total']} in total, oldest first"] + [_tx(t) for t in r["shown"]])
            if name == "trace_money":
                return self._trace(self.ledger.trace(str(args["transaction_id"]), args.get("direction") or "forward",
                                                     int(args.get("hours") or 24), 3, 3))
            return f"Error: there is no tool called {name}"
        except KeyError as e:
            return f"Error: {e.args[0]} is missing"
        except (TypeError, ValueError) as e:
            return f"Error: {e}"

    def _related(self, alert_id):
        group = self.group_of[alert_id]
        if len(group) == 1:
            return "No other alert shares an account with this one within 24 hours."
        txs = [self.packs[a]["transaction"] for a in group]
        hubs = Counter(a for t in txs for a in {t["from"], t["to"]}).most_common(3)
        return _clip([f"{len(group)} alerts in the group, this one included",
                      "Accounts in most alerts: " + ", ".join(f"{a} ({n})" for a, n in hubs if n > 1)]
                     + [_tx(t) for t in txs])

    def _summary(self, account, alert_id):
        s, at = self.ledger.summary(account), datetime.strptime(self.packs[alert_id]["transaction"]["time"], TIME)
        day = self.ledger.summary(account, (at - timedelta(hours=24)).strftime(TIME),
                                  (at - timedelta(minutes=1)).strftime(TIME))
        side = lambda d, who: (f"{d['transactions']} transactions {who} {d['different_accounts']} other accounts"
                               + (f", total {', '.join(d['totals'][:3])}" if d["transactions"] else ""))
        lines = [f"Account {account}",
                 f"IN THE 24 HOURS BEFORE THE ALERT: paid in {side(day['paid_in'], 'from')}; "
                 f"paid out {side(day['paid_out'], 'to')}",
                 "EVERYTHING BELOW IS THE WHOLE PERIOD, about 10 days and including after the alert. "
                 f"Payments to itself: {s['payments_to_itself']}"]
        for title, d in (("PAID IN", s["paid_in"]), ("PAID OUT", s["paid_out"])):
            lines.append(f"{title}: {d['transactions']} transactions, {d['different_accounts']} different accounts"
                         + (f", {d['first']} to {d['last']}; total {', '.join(d['totals'][:4])}" if d["transactions"] else ""))
            if d.get("payers_who_paid_no_one_else"):
                lines.append(f"Payers who have paid no one else: {d['payers_who_paid_no_one_else']}")
            if d["transactions"]:
                lines.append("Most frequent: " + ", ".join(
                    f"{x['account']} ({x['transactions']})" for x in d["most_frequent"][:3]))
                lines += ["Largest: " + _tx(t) for t in d["largest"][:2]]
        return _clip(lines)

    @staticmethod
    def _trace(t):
        if not t["links"]:
            return "Nothing found within that time."
        lines = []
        for x in t["links"]:
            came = x.get("after") or x.get("leads_to")
            tags = [f"step {x['hop']}", f"{'after' if 'after' in x else 'leads to'} {came}",
                    x.get("order") or f"{x['minutes_apart']} min apart"]
            tags += ["similar amount"] if x["similar_amount"] else []
            tags += ["back to the start account"] if x.get("back_to_start") else []
            lines.append(f"[{', '.join(tags)}] {_tx(x)}")
        return _clip(lines)


# ---------- the requests ----------
def fit(results, room):
    """Shorten the longest results, whole lines at a time, until together they fit in `room` characters."""
    results = list(results)
    while sum(map(len, results)) > room:
        i = max(range(len(results)), key=lambda j: len(results[j]))
        lines = [l for l in results[i].split("\n") if l != "(cut to save space)"]
        if len(lines) <= 1:
            break
        results[i] = "\n".join(lines[:-1] + ["(cut to save space)"])
    return results


def investigation(pack, state, max_lookups, limit):
    """The conversation so far, rebuilt from the saved lookups so it always fits."""
    system, evidence = SYSTEM + INVESTIGATE.format(n=max_lookups), render(pack)
    calls = state["lookups"]
    fixed = len(system) + len(evidence) + len(json.dumps(TOOLS)) + sum(len(c["arguments"]) + 60 for c in calls)
    results = fit([c["result"] for c in calls], limit - fixed)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": evidence}]
    for turn in sorted({c["turn"] for c in calls}):
        mine = [(c, r) for c, r in zip(calls, results) if c["turn"] == turn]
        messages.append({"role": "assistant", "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
            for c, _ in mine]})
        messages += [{"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": r} for c, r in mine]
    return messages


def found(state, room=10**9):
    """The lookups and notes as text for the report."""
    heads = [f"{c['name']} {c['arguments']}" for c in state["lookups"]]
    room -= sum(len(h) + 8 for h in heads) + len(state["notes"]) + 40
    parts = [f"[{i}] {h}\n{r}" for i, (h, r) in enumerate(
        zip(heads, fit([c["result"] for c in state["lookups"]], room)), 1)]
    if state["notes"]:
        parts.append("YOUR NOTES\n" + state["notes"])
    return "WHAT YOU FOUND WITH THE TOOLS\n" + ("\n\n".join(parts) or "(no lookups made)")


def numbers(text):
    return {round(float(a.replace(",", "")), 2): a for a in AMOUNT.findall(text)}


def problems(report, shown):
    """Ids and amounts in the report that the AI was never shown."""
    prose = " ".join([report["summary"], report["narrative"], *report["mitigating_factors"], *report["next_steps"],
                      *(f["finding"] for f in report["evidence"])])
    cited = {i for f in report["evidence"] for i in f["transaction_ids"]} | set(TX_ID.findall(prose))
    known = numbers(shown)
    return {"rounded_amounts": sorted({m.strip() for m in ROUNDED.findall(prose)}),
            "unknown_ids": sorted(cited - set(TX_ID.findall(shown))),
            "unknown_amounts": sorted(a for v, a in numbers(prose).items() if v not in known)}


class Agent:
    def __init__(self, lookups, key, model=MODELS["groq"], effort="medium", max_lookups=6, context_tokens=5200,
                 post=_post_json, retries=6, wait=20):
        self.lookups, self.model, self.effort, self.max_lookups = lookups, model, effort, max_lookups
        self.limit = int(context_tokens * CHARS_PER_TOKEN)
        self.post, self.retries, self.wait = post, retries, wait
        self.headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}",
                        "User-Agent": "aml-investigator"}

    def _post(self, url, body, headers):
        try:
            return self.post(url, body, headers)
        except urllib.error.HTTPError as e:
            if e.code == 429 and float(e.headers.get("Retry-After") or 0) > LONG_WAIT:
                raise QuotaExceeded(f"Groq's quota is used up for about {float(e.headers['Retry-After']) / 60:.0f} "
                                    "more minutes") from e
            raise

    def ask(self, state, build, **extra):
        """Send one request. build(limit) makes the messages, smaller if Groq says they are too big."""
        limit, bad = self.limit, 0
        while True:
            body = {"model": self.model, "messages": build(limit), "include_reasoning": False,
                    "reasoning_effort": self.effort, **extra}
            state["requests"] += 1
            try:
                data = _post_with_retries("Groq", GROQ_URL, body, self.headers, self._post, self.retries, self.wait)
            except urllib.error.HTTPError as e:
                detail = e.read()
                e.detail = detail  # the body can only be read once; main prints it
                if e.code == 413 and limit > self.limit * 0.5:
                    limit = int(limit * 0.8)
                    print("    request too big for the plan; sending a shorter one")
                    continue
                # The model wrote a tool call or report that doesn't fit its format: a bad draft, not a bad request.
                if e.code == 400 and (b"tool_use_failed" in detail or b"json_validate_failed" in detail) and bad < 2:
                    bad += 1
                    print(f"    the reply did not fit the format (try {bad} of 3)")
                    continue
                raise
            u = data.get("usage") or {}
            state["usage"]["input_tokens"] += u.get("prompt_tokens", 0)
            state["usage"]["output_tokens"] += u.get("completion_tokens", 0)
            state["usage"]["cache_read_input_tokens"] += (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
            return (data.get("choices") or [{}])[0]

    def investigate(self, pack, state, save):
        seen = {(c["name"], c["arguments"]) for c in state["lookups"]}
        while not state["done_looking"]:
            left = self.max_lookups - len(state["lookups"])
            if left <= 0:
                break
            message = self.ask(state, lambda limit: investigation(pack, state, self.max_lookups, limit),
                               tools=TOOLS, tool_choice="auto").get("message") or {}
            calls = message.get("tool_calls") or []
            if not calls:
                state["notes"] = (message.get("content") or "").strip()[:1200]
                break
            turn = len({c["turn"] for c in state["lookups"]}) + 1
            for n, call in enumerate(calls[:left]):
                name, raw = call["function"]["name"], call["function"].get("arguments") or "{}"
                try:
                    args = json.loads(raw)
                    if not isinstance(args, dict):
                        raise ValueError
                    raw = json.dumps(args, sort_keys=True)
                    result = ("You already made this lookup." if (name, raw) in seen
                              else self.lookups.run(pack["alert_id"], name, args))
                except ValueError:
                    raw, result = "{}", "Error: the arguments were not valid JSON"
                seen.add((name, raw))
                state["lookups"].append({"id": call.get("id") or f"call_{turn}_{n}", "turn": turn, "name": name,
                                         "arguments": raw, "result": result})
                print(f"    looked up {name} {raw}")
            save(state)
        state["done_looking"] = True
        save(state)

    def _report(self, pack, state, extra=""):
        def build(limit):
            system, evidence = SYSTEM + REPORT, render(pack)
            room = limit - len(system) - len(evidence) - len(json.dumps(SCHEMA)) - len(extra)
            return [{"role": "system", "content": system},
                    {"role": "user", "content": f"{evidence}\n\n{found(state, room)}{extra}"}]

        choice = self.ask(state, build, response_format={"type": "json_schema", "json_schema": {
            "name": "case_report", "strict": True, "schema": SCHEMA}})
        if choice.get("finish_reason") != "stop":
            raise ValueError(f"stopped early: {choice.get('finish_reason')}")
        try:
            return CaseReport.model_validate_json(choice["message"].get("content") or "").model_dump()
        except ValidationError as e:
            raise ValueError(f"reply did not match the report format ({e.error_count()} problems)") from None

    def case(self, pack, state=None, save=lambda state: None):
        state = state or {"lookups": [], "notes": "", "done_looking": False, "draft": None, "requests": 0,
                          "usage": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0}}
        self.investigate(pack, state, save)
        if state["draft"] is None:
            state["draft"] = self._report(pack, state)
            save(state)
        report = state["draft"]
        shown = render(pack) + "\n" + found(state)
        first = left = problems(report, shown)
        if any(first.values()):
            print(f"    self-check found {first}; asking for a fix")
            extra = ("\n\nYOUR DRAFT\n" + json.dumps(report) + "\n\nCHECK FAILED. ")
            if first["unknown_ids"] or first["unknown_amounts"]:
                extra += ("These are not in anything you were shown: " + ", ".join(first["unknown_ids"]
                          + first["unknown_amounts"]) + ". If one is a total you worked out, name the transactions "
                          "instead. ")
            if first["rounded_amounts"]:
                extra += ("These are rounded: " + ", ".join(first["rounded_amounts"]) + ". Write the exact amounts as "
                          "shown, and check that each belongs to the period you say it does. ")
            extra += "Return the whole report with only those corrected or removed."
            try:
                fixed = self._report(pack, state, extra)
                after = problems(fixed, shown)
                if sum(map(len, after.values())) < sum(map(len, first.values())):
                    report, left = fixed, after
            except ValueError as e:
                print(f"    the fix was not usable ({e}); keeping the draft")
        return {"report": report, "unknown_ids": left["unknown_ids"], "model": self.model, "version": "B",
                "self_check": {"first": first, "final": left}, "lookups": state["lookups"], "notes": state["notes"],
                "requests": state["requests"], "usage": state["usage"]}


def main(argv=None, post=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", help="comma-separated alert ids, or a file with one per line; default all alerts")
    ap.add_argument("--limit", type=int, default=1, help="how many cases to do in this run")
    ap.add_argument("--alerts", default=str(ROOT / "reports" / "alerts.json"))
    ap.add_argument("--ledger", default=str(DB))
    ap.add_argument("--out", default=str(ROOT / "reports" / "cases_b"))
    ap.add_argument("--model", default=MODELS["groq"])
    ap.add_argument("--effort", default="medium", choices=["low", "medium", "high"])
    ap.add_argument("--max-lookups", type=int, default=6)
    ap.add_argument("--context-tokens", type=int, default=5200,
                    help="largest request; 5200 leaves room for the reply in the free plan's 8,000 tokens a minute")
    args = ap.parse_args(argv)
    key = os.environ.get("GROQ_API_KEY")
    if not key and post is None:
        raise SystemExit("Set GROQ_API_KEY first (setx GROQ_API_KEY \"...\", then open a new terminal).")

    packs = json.loads(Path(args.alerts).read_text())
    lookups = Lookups(Ledger(args.ledger), packs)
    if args.ids:
        source = Path(args.ids)
        wanted = [w.strip() for w in (source.read_text().split() if source.exists() else args.ids.split(",")) if w.strip()]
        missing = [w for w in wanted if w not in lookups.packs]
        if missing:
            raise SystemExit(f"Not in {args.alerts}: {', '.join(missing)}")
        packs = [lookups.packs[w] for w in wanted]
    out, progress = Path(args.out), Path(args.out) / "_progress"
    progress.mkdir(parents=True, exist_ok=True)
    left = [p for p in packs if not (out / f"{p['alert_id']}.json").exists()]
    todo = left[: args.limit]
    print(f"{len(packs)} alerts, {len(packs) - len(left)} already done; investigating {len(todo)} with {args.model}")

    agent = Agent(lookups, key, args.model, args.effort, args.max_lookups, args.context_tokens, post or _post_json)
    for n, pack in enumerate(todo, 1):
        aid, saved = pack["alert_id"], progress / f"{pack['alert_id']}.json"
        state = json.loads(saved.read_text() or "null") if saved.exists() else None
        print(f"  [{n}/{len(todo)}] {aid}" + (" (carrying on from last time)" if state else ""))
        start = time.time()
        try:
            result = agent.case(pack, state, lambda s: saved.write_text(json.dumps(s)))
        except QuotaExceeded as e:
            print(f"    {e}. Progress is saved; run the same command again later.")
            break
        except TimeoutError as e:
            print(f"    {e}. Progress is saved; run the same command again.")
            break
        except urllib.error.HTTPError as e:
            print(f"    Groq error {e.code}: {getattr(e, 'detail', b'')[:300].decode(errors='replace') or 'no reason given'}")
            if e.code in (401, 403, 404):
                break  # a bad key or model fails the same way for every alert
            continue
        except urllib.error.URLError as e:
            print(f"    network error ({e.reason}); stopping")
            break
        except ValueError as e:
            print(f"    {e}; not saved, run again to retry")
            continue
        case = {"alert_id": aid, "status": "pending_review",
                "created": datetime.now(timezone.utc).isoformat(timespec="seconds"), **result}
        (out / f"{aid}.json").write_text(json.dumps(case, indent=2))
        saved.write_text("")  # finished; emptied rather than deleted, as some synced folders block deletes
        r, u = result["report"], result["usage"]
        check = "clean" if not any(result["self_check"]["final"].values()) else f"problems {result['self_check']['final']}"
        print(f"    {r['recommendation']}, {r['risk_level']} risk; {len(result['lookups'])} lookups, check {check}, "
              f"{u['input_tokens'] + u['output_tokens']:,} tokens, {time.time() - start:.0f}s")


if __name__ == "__main__":
    main()
