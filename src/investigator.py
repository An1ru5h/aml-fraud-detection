"""Draft a case report for each alert with an AI model. A person then approves or rejects it.

Usage: python src/investigator.py --limit 5                      (Gemini, free tier)
       python src/investigator.py --provider groq --limit 5      (Groq, free tier)
       python src/investigator.py --provider claude --limit 5    (Claude, paid)
Run alerts.py first. --limit sets how many alerts to draft (highest scores first), since
calls cost money or use up a free daily quota. Alerts that already have a case file are skipped.
Keys are read from the environment: GEMINI_API_KEY for Gemini; GROQ_API_KEY for Groq;
ANTHROPIC_API_KEY or an `ant auth login` sign-in for Claude.
"""
import argparse
import io
import json
import math
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Literal

import anthropic
from pydantic import BaseModel, ValidationError

ROOT = Path(__file__).resolve().parent.parent
MODELS = {"gemini": "gemini-4-hydrogen", "groq": "openai/gpt-oss-120b", "claude": "claude-opus-5-5"}
PRICE_PER_MTOK = {"claude-opus-5-5": (4.00, 20.00), "claude-haiku-5-5": (0.10, 0.50),
                  "gemini-4-hydrogen": (0.0, 0.0),
                  "openai/gpt-oss-120b": (0.0, 0.0)}  # input, output; free tiers. For the estimate only
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
KEYS = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY"}
RETRYABLE = (429, 500, 502, 503, 504)  # rate limited, or the service is overloaded: wait and retry

TYPOLOGIES = ["fan-out", "fan-in", "cycle", "scatter-gather", "gather-scatter", "bipartite",
              "stack", "pass-through", "rapid-movement", "structuring", "none-identified"]

SYSTEM = """\
You review alerts from a bank's transaction-monitoring model and draft a case for a human \
investigator, who makes the decision. Your report is a draft for them to check, not a verdict.

The data comes from IBM's synthetic anti-money-laundering simulator. The laundering patterns \
it generates are: fan-out (one account pays many), fan-in (many pay one), cycle (money returns \
to where it started), scatter-gather (one account pays several intermediaries that all pay one \
destination), gather-scatter (fan-in followed by fan-out), bipartite (a set of accounts paying \
another set) and stack (layers of bipartite transfers). You may also see pass-through (money \
received and quickly sent on), rapid movement and structuring (amounts kept just under a limit).

For each alert you get the flagged transaction; the model's score and its rank among all test \
transactions; the features the model used; the sender's and receiver's transactions in the 24 \
hours before it, which is all the model saw; and their transactions in the 24 hours after it, \
which the model did not see but an investigator would check. You also get their other \
transactions in the same minute as the alert, which the model did not see either. Timestamps \
only go to the minute, so the order of those relative to the alert is unknown: never say one \
of them came before or after the alert, or "just before" or "immediately after" it; say it was \
in the same minute. Accounts are written bank_account. \
Each list shows at most 16 transactions, with the full count given. Model scores of other \
transactions are shown too; like the alert's own score, they are leads, not proof.

In the report:
- Explain in plain language what in the evidence looks like laundering, and what argues against \
it. A high score alone is not a reason: say what the transactions show.
- Name a pattern only when the transactions show it. Back each finding with the ids of the \
transactions that show it, using only ids that appear in the evidence.
- Recommend escalate, close or needs_more_information. Close when the activity looks ordinary; \
ask for more information when the evidence is thin or mixed.
- Next steps are concrete checks the investigator can make.
- The narrative is a short draft for a suspicious activity report: who, what, when, how much, \
and why it is suspicious, using only facts from the evidence.
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "Two or three sentences."},
        "risk_level": {"type": "string", "enum": ["high", "medium", "low"]},
        "recommendation": {"type": "string", "enum": ["escalate", "close", "needs_more_information"]},
        "typologies": {"type": "array", "items": {"type": "string", "enum": TYPOLOGIES}},
        "evidence": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "finding": {"type": "string"},
                "transaction_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["finding", "transaction_ids"],
            "additionalProperties": False,
        }},
        "mitigating_factors": {"type": "array", "items": {"type": "string"}},
        "next_steps": {"type": "array", "items": {"type": "string"}},
        "narrative": {"type": "string"},
    },
    "required": ["summary", "risk_level", "recommendation", "typologies", "evidence",
                 "mitigating_factors", "next_steps", "narrative"],
    "additionalProperties": False,
}


class Finding(BaseModel):
    finding: str
    transaction_ids: List[str]


class CaseReport(BaseModel):
    summary: str
    risk_level: Literal["high", "medium", "low"]
    recommendation: Literal["escalate", "close", "needs_more_information"]
    typologies: List[Literal[tuple(TYPOLOGIES)]]
    evidence: List[Finding]
    mitigating_factors: List[str]
    next_steps: List[str]
    narrative: str


def _line(tx):
    parts = [tx["id"], tx["time"], f"{tx['from']} -> {tx['to']}", f"paid {tx['paid']}"]
    if "received" in tx:
        parts.append(f"received {tx['received']}")
    parts += [tx["format"], f"score {tx['model_score']}"]
    return " | ".join(parts)


def render(pack):
    """The evidence pack as compact text for the prompt."""
    m = pack["model"]
    out = [
        f"ALERT {pack['alert_id']}",
        _line(pack["transaction"]),
        f"Model score {m['score']} (alert threshold {m['threshold']}), rank {m['rank']:,} "
        f"of {m['out_of']:,} test transactions.",
        "",
        "FEATURES THE MODEL USED",
        *(f"{k}: {v}" for k, v in pack["features"].items()),
    ]
    titles = {
        ("before", "sender_sent"): "SENDER'S PAYMENTS, 24 HOURS BEFORE",
        ("before", "sender_received"): "PAYMENTS INTO SENDER, 24 HOURS BEFORE",
        ("before", "receiver_sent"): "RECEIVER'S PAYMENTS, 24 HOURS BEFORE",
        ("before", "receiver_received"): "PAYMENTS INTO RECEIVER, 24 HOURS BEFORE",
        ("during", "same_minute"): ("SENDER'S AND RECEIVER'S OTHER TRANSACTIONS IN THE SAME MINUTE, "
                                    "ORDER UNKNOWN (not seen by the model)"),
        ("after", "receiver_sent"): "RECEIVER'S PAYMENTS, 24 HOURS AFTER (not seen by the model)",
        ("after", "sender_sent"): "SENDER'S PAYMENTS, 24 HOURS AFTER (not seen by the model)",
    }
    order = {"before": "newest first", "during": "order relative to the alert unknown", "after": "oldest first"}
    for (when, group), title in titles.items():
        if group not in pack.get(when, {}):
            continue  # packs made before a group existed
        g = pack[when][group]
        out += ["", f"{title}: {g['total']} in total, {order[when]}"]
        out += [_line(tx) for tx in g["shown"]] or ["(none)"]
    return "\n".join(out)


def evidence_ids(pack):
    ids = {pack["transaction"]["id"]}
    for when in ("before", "during", "after"):
        for g in pack.get(when, {}).values():
            ids.update(tx["id"] for tx in g["shown"])
    return ids


def unknown_ids(report, pack):
    """Transaction ids the report cites that are not in the evidence."""
    known = evidence_ids(pack)
    return sorted({i for f in report.evidence for i in f.transaction_ids} - known)


class QuotaExceeded(Exception):
    pass


def _post_json(url, body, headers, timeout=300):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def _post_with_retries(name, url, body, headers, post, retries, wait):
    """POST and return the JSON reply. Waits and retries when rate limited or overloaded; one retry
    when nothing replies. Raises QuotaExceeded when retries run out, so the run stops."""
    timeouts = 0
    for attempt in range(retries + 1):
        try:
            return post(url, body, headers)
        except urllib.error.HTTPError as e:  # the server answered with an error
            if e.code not in RETRYABLE:
                raise
            busy = e.code != 429
            if attempt == retries:
                raise QuotaExceeded(f"{name} is overloaded (error {e.code})" if busy
                                    else f"{name} rate limit or daily quota reached") from e
            pause = math.ceil(float(e.headers.get("Retry-After") or wait * (attempt + 1)))
            print(f"    {name + ' overloaded' if busy else 'rate limited'} (error {e.code}); waiting {pause}s")
            time.sleep(pause)
        except (TimeoutError, urllib.error.URLError) as e:  # no answer at all
            if not (isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)):
                raise  # e.g. no network: not worth retrying
            timeouts += 1
            if timeouts > 1:
                raise TimeoutError(f"no reply from {name}, twice") from e
            print("    no reply in time; trying once more")
    raise QuotaExceeded(f"{name} gave no usable reply after several attempts")


def investigate_groq(pack, model=MODELS["groq"], effort="medium", api_key=None, post=_post_json,
                     retries=3, wait=30):
    """One call to Groq's chat completions API (OpenAI format), with the same prompt and report
    format as the other providers. Strict mode makes the reply follow SCHEMA."""
    body = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": render(pack)}],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "case_report", "strict": True, "schema": SCHEMA}},
        "reasoning_effort": effort if effort in ("low", "medium", "high") else "high",
        "include_reasoning": False,  # we only keep the report
    }
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}",
               "User-Agent": "aml-investigator"}
    for tries in range(1, 4):
        try:
            data = _post_with_retries("Groq", GROQ_URL, body, headers, post, retries, wait)
            break
        except urllib.error.HTTPError as e:
            # In strict mode Groq checks the reply itself and returns 400 json_validate_failed when the
            # model wrote one that doesn't fit the schema. That is one bad draft, not a bad request.
            if e.code != 400:
                raise
            detail = e.read()
            if b"json_validate_failed" not in detail:
                e.fp = io.BytesIO(detail)  # so the caller can still print it
                raise
            print(f"    reply did not fit the report format (try {tries} of 3)")
    else:
        empty = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0}
        return {"error": "reply did not fit the report format, 3 tries", "model": model, "usage": empty}
    u = data.get("usage", {})
    usage = {"input_tokens": u.get("prompt_tokens", 0), "output_tokens": u.get("completion_tokens", 0),
             "cache_read_input_tokens": (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0)}
    choice = (data.get("choices") or [{}])[0]
    if choice.get("finish_reason") != "stop":
        return {"error": f"stopped early: {choice.get('finish_reason')}", "model": model, "usage": usage}
    try:
        report = CaseReport.model_validate_json(choice["message"]["content"] or "")
    except ValidationError as e:
        return {"error": f"reply did not match the report format ({e.error_count()} problems)",
                "model": model, "usage": usage}
    return {"report": report.model_dump(), "unknown_ids": unknown_ids(report, pack),
            "model": data.get("model", model), "usage": usage}


def investigate_gemini(pack, model=MODELS["gemini"], effort="medium", api_key=None, post=_post_json,
                       retries=3, wait=30):
    """One call to Gemini's Interactions API, with the same prompt and report format as Claude."""
    body = {
        "model": model,
        "system_instruction": SYSTEM,
        "input": render(pack),
        "response_format": {"type": "text", "mime_type": "application/json", "schema": SCHEMA},
        "generation_config": {"thinking_level": effort if effort in ("low", "medium", "high") else "high"},
        "store": False,  # don't keep the interaction on Google's side
    }
    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key,
               "Api-Revision": "2026-05-20"}
    data = _post_with_retries("Gemini", GEMINI_URL, body, headers, post, retries, wait)
    u = data.get("usage", {})
    usage = {"input_tokens": u.get("total_input_tokens", 0),
             "output_tokens": u.get("total_output_tokens", 0) + u.get("total_thought_tokens", 0),
             "cache_read_input_tokens": u.get("total_cached_tokens", 0)}
    if data.get("status") != "completed":
        detail = "; ".join(e.get("message", "") for e in data.get("errors", []))
        return {"error": f"status {data.get('status')} {detail}".strip(), "model": model, "usage": usage}
    outputs = [s for s in data.get("steps", []) if s.get("type") == "model_output"]
    text = "".join(b.get("text", "") for b in (outputs[-1]["content"] if outputs else [])
                   if b.get("type") == "text")
    try:
        report = CaseReport.model_validate_json(text)
    except ValidationError as e:
        return {"error": f"reply did not match the report format ({e.error_count()} problems)",
                "model": model, "usage": usage}
    return {"report": report.model_dump(), "unknown_ids": unknown_ids(report, pack),
            "model": data.get("model", model), "usage": usage}


def investigate(client, pack, model=MODELS["claude"], effort="medium"):
    response = client.beta.messages.create(
        model=model,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # if the model declines, the API retries on a fallback model
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": render(pack)}],
    )
    usage = {"input_tokens": response.usage.input_tokens,
             "output_tokens": response.usage.output_tokens,
             "cache_read_input_tokens": response.usage.cache_read_input_tokens or 0}
    if response.stop_reason != "end_turn":
        return {"error": f"stopped early: {response.stop_reason}", "model": response.model, "usage": usage}
    text = next(b.text for b in response.content if b.type == "text")
    try:
        report = CaseReport.model_validate_json(text)
    except ValidationError as e:
        return {"error": f"reply did not match the report format ({e.error_count()} problems)",
                "model": response.model, "usage": usage}
    return {"report": report.model_dump(), "unknown_ids": unknown_ids(report, pack),
            "model": response.model, "usage": usage}


def main(argv=None, client=None, post=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="gemini", choices=["gemini", "groq", "claude"])
    ap.add_argument("--alerts", default=str(ROOT / "reports" / "alerts.json"))
    ap.add_argument("--out", default=str(ROOT / "reports" / "cases"))
    ap.add_argument("--limit", type=int, default=5, help="how many alerts to draft, highest scores first")
    ap.add_argument("--ids", help="draft only these alerts: comma-separated ids, or a file with one per line")
    ap.add_argument("--model", help="defaults to gemini-4-hydrogen, openai/gpt-oss-120b or claude-opus-5-5")
    ap.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--pause", type=float, default=None,
                    help="seconds between calls; default 5 for the free tiers (Gemini, Groq), 0 for Claude")
    args = ap.parse_args(argv)
    model = args.model or MODELS[args.provider]
    pause = args.pause if args.pause is not None else (5.0 if args.provider in KEYS else 0.0)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    packs = json.loads(Path(args.alerts).read_text())
    if args.ids:
        source = Path(args.ids)
        wanted = (source.read_text().split() if source.exists() else args.ids.split(","))
        wanted = [w.strip() for w in wanted if w.strip()]
        by_id = {p["alert_id"]: p for p in packs}
        missing = [w for w in wanted if w not in by_id]
        if missing:
            raise SystemExit(f"Not in {args.alerts}: {', '.join(missing)}")
        packs = [by_id[w] for w in wanted]
    todo = [p for p in packs if not (out / f"{p['alert_id']}.json").exists()][: args.limit]
    print(f"{len(packs):,} alerts; drafting {len(todo)} with {model}")

    if args.provider in KEYS:
        name = KEYS[args.provider]
        key = os.environ.get(name)
        if not key and post is None:
            raise SystemExit(f"Set {name} first (setx {name} \"...\", then open a new terminal).")
        call = investigate_gemini if args.provider == "gemini" else investigate_groq
        run = lambda pack: call(pack, model, args.effort, key, post or _post_json)
    else:
        client = client or anthropic.Anthropic()
        run = lambda pack: investigate(client, pack, model, args.effort)

    spent_in = spent_out = skipped_in_a_row = 0
    for n, pack in enumerate(todo, 1):
        if n > 1 and pause:
            time.sleep(pause)
        try:
            result = run(pack)
        except QuotaExceeded as e:
            print(f"  {pack['alert_id']}: {e}; stopping. Run again later to continue.")
            break
        except TimeoutError as e:
            skipped_in_a_row += 1
            print(f"  [{n}/{len(todo)}] {pack['alert_id']}: {e}; skipped")
            if skipped_in_a_row >= 2:
                print("  Two alerts in a row got no reply; stopping. Check the network and run again.")
                break
            continue
        except urllib.error.HTTPError as e:
            print(f"  {pack['alert_id']}: {args.provider} error {e.code}: {e.read()[:300]!r}")
            if e.code in (400, 401, 403, 404):
                break  # a bad key, model or request fails the same way for every alert
            continue
        except anthropic.APIStatusError as e:
            print(f"  {pack['alert_id']}: API error {e.status_code}: {e.message}")
            continue
        except (anthropic.APIConnectionError, urllib.error.URLError):
            print(f"  {pack['alert_id']}: network error; stopping")
            break
        skipped_in_a_row = 0
        case = {"alert_id": pack["alert_id"], "status": "pending_review",
                "created": datetime.now(timezone.utc).isoformat(timespec="seconds"), **result}
        spent_in += result["usage"]["input_tokens"]
        spent_out += result["usage"]["output_tokens"]
        if "error" in result:
            print(f"  [{n}/{len(todo)}] {pack['alert_id']}: {result['error']}; not saved")
            continue
        (out / f"{pack['alert_id']}.json").write_text(json.dumps(case, indent=2))
        r = result["report"]
        flag = f"  (cites unknown ids: {result['unknown_ids']})" if result["unknown_ids"] else ""
        print(f"  [{n}/{len(todo)}] {pack['alert_id']}: {r['recommendation']}, {r['risk_level']} risk{flag}")

    price = PRICE_PER_MTOK.get(model)
    cost = f", about ${(spent_in * price[0] + spent_out * price[1]) / 1e6:.2f}" if price else ""
    print(f"Tokens: {spent_in:,} in, {spent_out:,} out{cost}. Cases in {out}")


if __name__ == "__main__":
    main()
