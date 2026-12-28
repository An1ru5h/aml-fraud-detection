"""Investigate your own payment alerts.

  python aml.py load payments.csv --alerts alerts.csv     read your files (try it with examples/)
  python aml.py watch FOLDER                              live: read new payment files as they arrive, and raise alerts
  python aml.py checks PAY-1292                           facts about any payment, worked out by code; no AI
  python aml.py investigate PAY-1292                      an AI report on one alert
  python aml.py serve                                     start the API on this computer
  python aml.py key                                       show the API key
  python aml.py check-ai                                  see whether the AI service can be reached
  python aml.py mcp                                       the MCP server; your AI app starts this itself
"""
import argparse
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))


def pairs(text):
    out = {}
    for part in filter(None, (text or "").split(",")):
        field, eq, column = part.partition("=")
        if not eq:
            raise ValueError(f"write columns as field=column, not '{part}'")
        out[field.strip()] = column.strip()
    return out


def api_key(books):
    """AML_API_KEY if you set it. Otherwise a key made once and kept beside your data, so it stays the same."""
    key = os.environ.get("AML_API_KEY")
    if key:
        if len(key) < 16:
            raise ValueError("AML_API_KEY is too short. Use at least 16 characters")
        return key
    file = Path(books).with_name("api_key.txt")
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:  # only you can read it
            f.write(secrets.token_urlsafe(24))
    return file.read_text().strip()


def show(r):
    """One finished investigation as text."""
    report, review = r["report"], r["review"]
    out = [f"\nAI recommendation: {report['recommendation'].replace('_', ' ')} ({report['risk_level']} risk)", "", report["summary"], "", "Findings"]
    out += [f"- {f['finding']} [{', '.join(f['transaction_ids'])}]" for f in report["evidence"]]
    out += ["", "Against", *(f"- {m}" for m in report["mitigating_factors"] or ["None given."]), "", "Next steps", *(f"- {m}" for m in report["next_steps"])]
    left = [x for v in r["self_check"]["final"].values() for x in v]
    out += ["", "Code check: " + (f"not in the evidence or rounded: {', '.join(left)}" if left else "every payment id and amount was in the evidence.")]
    if not review["done"]:
        out += ["Second look: it could not be completed."]
    elif review["problems"]:
        out += [f"Second look: {len(review['problems'])} problem(s) found; the report was {'rewritten' if review['rewritten'] else 'NOT changed'}."]
        out += [f"- {p['claim']}: {p['why']}" for p in review["problems"]]
    else:
        out += ["Second look: no problems found."]
    return "\n".join(out + ["", "This is a draft. Read it critically; the decision is yours."])


def main(argv=None):
    from books import BOOKS, Books
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--books", default=os.environ.get("AML_BOOKS", str(BOOKS)), help="where your data is kept")
    sub = ap.add_subparsers(dest="command", required=True)
    load = sub.add_parser("load", help="read payments and alerts from CSV files")
    load.add_argument("payments")
    load.add_argument("--alerts", help="CSV with one row per flagged payment")
    load.add_argument("--alert-columns", help='like "payment_id=Txn,score=Risk"')
    load.add_argument("--find-alerts", action="store_true", help="look for alerts with the checks, as well as any you give")
    live = sub.add_parser("watch", help="read new CSV files in a folder as they arrive, and raise alerts")
    live.add_argument("folder")
    live.add_argument("--every", type=float, default=5, help="seconds between looks")
    for p in (load, live):
        p.add_argument("--columns", help='which column is which, like "sender=From Acct,amount=Total"')
        p.add_argument("--currency", help="if the file has no currency column")
        p.add_argument("--dates", choices=["day-first", "month-first"], help="how dates like 03/04/2026 are written")
    serve = sub.add_parser("serve", help="start the API")
    serve.add_argument("--host", default="127.0.0.1", help="127.0.0.1 (the default) means only this computer can reach it")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--find-alerts", action="store_true", help="check every payment that comes in, and raise alerts")
    for name, what in (("checks", "facts about any payment, without AI"), ("investigate", "an AI report on one alert")):
        one = sub.add_parser(name, help=what)
        one.add_argument("payment_id")
        if name == "investigate":
            one.add_argument("--again", action="store_true", help="start over instead of showing the report that is already there")
    sub.add_parser("key", help="show the API key")
    sub.add_parser("check-ai", help="see whether the AI service can be reached")
    sub.add_parser("mcp", help="start the MCP server")
    args = ap.parse_args(argv)

    try:
        if args.command == "load":
            import load_csv
            rows, use, warnings = load_csv.payments(args.payments, pairs(args.columns), args.currency, args.dates)
            flagged, alert_use = load_csv.alerts(args.alerts, pairs(args.alert_columns)) if args.alerts else ([], {})
            print("Payments: " + ", ".join(f"{f} = '{c}'" for f, c in use.items()))
            if alert_use:
                print("Alerts:   " + ", ".join(f"{f} = '{c}'" for f, c in alert_use.items()))
            known = {r["id"].strip() for r in rows}
            books = Books(args.books, create=True)
            for a in flagged:  # check before anything is stored
                if a["payment_id"] not in known:
                    books.inside(a["payment_id"])
            done = books.add_payments(rows)
            books.add_alerts(flagged)
            for w in warnings:
                print("Note:", w)
            print(f"Stored {done['added']:,} payments ({done['already_stored']:,} were already there) and {len(flagged):,} alerts in {args.books}")
            if args.find_alerts or not books.packs():
                import watch
                print("Checking the payments for alerts. Allow about a minute for every 10,000.", flush=True)
                found = watch.scan(books)
                print(f"The checks raised {len(found):,} alert(s). They only know simple patterns, so no alert doesn't mean no risk.")
                print(watch.describe(books, found[:10]))
        elif args.command == "watch":
            import watch
            try:
                watch.watch(Books(args.books, create=True), args.folder, max(1, args.every), lambda x: print(x, flush=True),
                            columns=pairs(args.columns), currency=args.currency, dates=args.dates)
            except KeyboardInterrupt:
                print("Stopped.")
        elif args.command == "serve":
            import uvicorn
            from api import create
            key = api_key(args.books)
            print("API key: the same one every time. To see it, run: python aml.py key")
            print(f"Try it in your browser: http://{args.host}:{args.port}/docs", flush=True)
            uvicorn.run(create(Books(args.books, create=True), key, find_alerts=args.find_alerts), host=args.host, port=args.port, log_level="warning")
        elif args.command == "checks":
            import checking
            books = Books(args.books)
            alert_id = books.inside(args.payment_id)
            r = books.outside(checking.run(books, alert_id))
            for f in r["facts"]:
                print(f"- [{f['points_to']}] {f['fact']} ({', '.join(f['payments'][:9])}{', ...' if len(f['payments']) > 9 else ''})")
            for f in r["failed"]:
                print(f"! {f['check']} did not run: {f['error']}")
        elif args.command == "investigate":
            import json
            import own_ai
            books = Books(args.books)
            alert_id = books.inside(args.payment_id)
            books.evidence(alert_id)
            job = books.job(alert_id)
            if job and job["state"] == "done" and ("review" not in json.loads(job["result"]) or args.again):
                job = None  # asked to start over, or a report from before the second look existed
            if not job or job["state"] != "done":
                if not own_ai.ready():
                    raise ValueError("no AI key was found. Save a Groq key as GROQ_API_KEY first")
                if not job:
                    books.save_job(alert_id, "queued")
                print("The payments around this alert are being sent to the AI service. This takes a few minutes.", flush=True)
                own_ai.investigate(books, alert_id)
                job = books.job(alert_id)
            if job["state"] != "done":
                raise ValueError(job["message"])
            print(show(books.outside(json.loads(job["result"]))))
        elif args.command == "check-ai":
            import own_ai
            works, message = own_ai.check()
            print(message)
            if not works:
                raise SystemExit(1)
        elif args.command == "key":
            print(api_key(args.books))
        else:
            os.environ["AML_BOOKS"] = args.books
            from own_mcp import server
            server.run()
    except (ValueError, LookupError, FileNotFoundError) as e:
        raise SystemExit(f"Error: {e.args[0] if isinstance(e, LookupError) else e}")


if __name__ == "__main__":
    main()
