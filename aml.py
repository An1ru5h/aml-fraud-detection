"""Investigate your own payment alerts.

  python aml.py load payments.csv --alerts alerts.csv     read your files (try it with examples/)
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


def main(argv=None):
    from books import BOOKS, Books
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--books", default=os.environ.get("AML_BOOKS", str(BOOKS)), help="where your data is kept")
    sub = ap.add_subparsers(dest="command", required=True)
    load = sub.add_parser("load", help="read payments and alerts from CSV files")
    load.add_argument("payments")
    load.add_argument("--alerts", help="CSV with one row per flagged payment")
    load.add_argument("--columns", help='which column is which, like "sender=From Acct,amount=Total"')
    load.add_argument("--alert-columns", help='like "payment_id=Txn,score=Risk"')
    load.add_argument("--currency", help="if the file has no currency column")
    load.add_argument("--dates", choices=["day-first", "month-first"], help="how dates like 03/04/2026 are written")
    serve = sub.add_parser("serve", help="start the API")
    serve.add_argument("--host", default="127.0.0.1", help="127.0.0.1 (the default) means only this computer can reach it")
    serve.add_argument("--port", type=int, default=8000)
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
            if not flagged:
                print("No alerts yet. This tool investigates alerts; it doesn't find them. Add some with --alerts or through the API.")
        elif args.command == "serve":
            import uvicorn
            from api import create
            key = api_key(args.books)
            print("API key: the same one every time. To see it, run: python aml.py key")
            print(f"Try it in your browser: http://{args.host}:{args.port}/docs", flush=True)
            uvicorn.run(create(Books(args.books, create=True), key), host=args.host, port=args.port, log_level="warning")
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
