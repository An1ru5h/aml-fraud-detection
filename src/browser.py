"""The website: this runs inside the visitor's browser, so a chosen file never leaves their computer.

browser.js starts it. Everything is kept in memory and is gone when the tab is closed. There is no AI here.
"""
import json
import os
from pathlib import Path

import simple
import watch
from books import Books

WORK = Path(os.environ.get("AML_WORK", "/work"))  # a folder in the tab's memory; tests use a real one
books = Books(WORK / "books.db", create=True)
AT_ONCE = 50  # payments checked between two updates of the progress bar


def ask(path, body="null"):
    """Answers one question from the page. Returns JSON: {"ok": ...} or {"error": "..."}."""
    body = json.loads(body)
    try:
        return json.dumps({"ok": answer(path, body)})
    except (ValueError, LookupError) as e:
        return json.dumps({"error": str(e)})


def answer(path, body):
    if path == "/page/state":
        watch.scan(books, most=AT_ONCE)
        return simple.state(books)
    if path == "/page/file":
        return simple.look(WORK / body["name"])
    if path == "/page/load":
        file = WORK / Path(body.pop("file")).name
        done = simple.load(books, file, **body)
        file.unlink()
        return done
    if path == "/page/example":
        return simple.example(books)
    if path == "/page/cases":
        return simple.cases(books)
    if path == "/page/clear":
        books.clear()
        return {"cleared": True}
    raise ValueError(f"there is no {path}")
