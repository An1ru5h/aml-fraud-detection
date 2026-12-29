"""What the website does with a file: read it, store its payments and describe what the checks found. browser.py runs it."""
import re
from pathlib import Path

import checking
import load_csv
import watch
from groups import group_alerts

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "payments.csv"
TITLES = {"came_back": "Money went in a circle", "passed_on": "Money came in and went straight out",
          "just_under_limit": "Several payments just under a limit"}


def plain(message):
    """The loader's messages mention commands. On the page there are boxes for the same choices."""
    message = re.sub(r"[.,]? ?Say which: --.*$", ". Choose the right one above.", str(message), flags=re.S)
    return re.sub(r"[.,:]? ?(If every payment is in one currency, )?add it: --currency \w+$", ". Choose the currency above.", message)


def cases(books):
    """Linked alerts as cases, the most pressing first, with the facts and the payments that show them."""
    packs = {p["alert_id"]: p for p in books.packs()}
    checks, out, stories = checking.load(), [], []
    for group in group_alerts(list(packs.values()))[:100]:
        found = [f for a in group[:20] for f in checking.run(books, a, checks)["facts"]]
        ids = {*group, *(p for f in found if f["points_to"] == "suspicious" for p in f["payments"])}
        same = [s for s in stories if s["ids"] & ids]  # the same payments, so to a person it is one story
        for s in same:
            stories.remove(s)
        stories.append({"ids": ids.union(*(s["ids"] for s in same)), "group": [a for s in same for a in s["group"]] + group,
                        "found": [f for s in same for f in s["found"]] + found})
    stories.sort(key=lambda s: -max(packs[a]["score"] or 0 for a in s["group"]))
    for story in stories[:50]:
        group, facts, seen = story["group"], [], set()
        for f in story["found"]:
            mark = (f["check"], frozenset(f["payments"]))
            if mark not in seen and f["points_to"] != "neutral":
                seen.add(mark)
                facts.append(f)
        named = [n for n in TITLES if any(f["check"] == n for f in facts if f["points_to"] == "suspicious")]
        best = max(group, key=lambda a: packs[a]["score"] or 0)
        ids = {*group, *(p for f in facts for p in f["payments"])}
        with books._open() as con:
            rows = con.execute(f"SELECT * FROM tx WHERE id IN ({','.join('?' * len(ids))}) ORDER BY t, id", [int(i[1:]) for i in ids]).fetchall()
            shown = [{**books._show(con, r), "has_alert": f"T{r['id']}" in packs} for r in rows[:40]]
        out.append({"id": best, "title": TITLES[named[0]] if named else "A payment was flagged", "kinds": [TITLES[n] for n in named],
                    "reasons": sorted({packs[a]["reason"] for a in group if packs[a]["reason"] and not packs[a]["reason"].startswith(watch.FOUND)}),
                    "alerts": group, "facts": facts, "payments": shown, "payments_total": len(rows)})
    return books.outside(out)


def look(file):
    """Say what is in a file: its columns, which is probably which, and its first rows. Nothing is stored."""
    try:
        df = load_csv.read(file)
    except Exception:
        raise ValueError("This file could not be opened as a table. Save it as CSV or Excel (.xlsx) and try again.") from None
    if df.empty:
        raise ValueError("This file has no rows.")
    guess = {}
    for field in load_csv.NAMES:
        try:
            guess |= load_csv.match(list(df.columns), {field: load_csv.NAMES[field]}, {})
        except ValueError:  # two columns could be it, so the person chooses
            pass
    unclear = False
    if "time" in guess:
        try:
            load_csv.times(df[guess["time"]])
        except ValueError as e:
            unclear = "day/month or month/day" in str(e)
    return {"file": Path(file).name, "rows": len(df), "columns": [str(c) for c in df.columns], "guess": guess, "dates_unclear": unclear,
            "first_rows": [[str(v)[:60] for v in r] for r in df.head(3).itertuples(index=False)]}


def load(books, file, columns, currency=None, dates=None, no_ids=False):
    try:
        rows, _, notes = load_csv.payments(file, columns, currency, dates, no_ids)
        return {**books.add_payments(rows), "notes": notes}
    except ValueError as e:
        raise ValueError(plain(e)) from None


def example(books):
    if books.latest(1)["payments_stored"]:
        raise ValueError("Clear the payments that are here first, so the example isn't mixed with them.")
    return books.add_payments(load_csv.payments(EXAMPLE)[0])


def state(books):
    now = books.latest(1)
    return {"payments": now["payments_stored"], "records_end": now["records_end"], "left_to_check": watch.left(books),
            "example": now["payments_stored"] == 476 and books.has("PAY-1301", "Northgate Imports")}
