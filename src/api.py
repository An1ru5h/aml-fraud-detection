"""The API: send payments and alerts, get back the case, the money trail and an AI report.

Start it with:  python aml.py serve      Then open http://127.0.0.1:8000/docs to try every request in the browser.
It runs on your own computer or server. Every request needs the key in the X-API-Key header. There is no request that
approves or closes a case: the report is a draft for a person.
"""
import hmac
import json
import queue
import threading
from contextlib import asynccontextmanager
from datetime import datetime
from typing import List, Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field

import checking
from books import Conflict


class Payment(BaseModel):
    id: str = Field(examples=["PAY-1001"], description="Your own id for the payment")
    time: datetime = Field(examples=["2026-12-28T09:30:00"], description="Times with a zone are turned into UTC. Kept to the minute")
    sender: str = Field(examples=["AC-100"])
    receiver: str = Field(examples=["AC-200"])
    amount: float = Field(gt=0, examples=[9500.0])
    currency: str = Field(examples=["AUD"])
    received_amount: Optional[float] = Field(None, gt=0, description="Only if a different amount arrived")
    received_currency: Optional[str] = None
    type: Optional[str] = Field(None, examples=["bank transfer"])


class Payments(BaseModel):
    payments: List[Payment] = Field(min_length=1, max_length=10_000)


class Alert(BaseModel):
    payment_id: str = Field(examples=["PAY-1001"])
    score: Optional[float] = Field(None, description="From your own system, if it gives one")
    reason: Optional[str] = Field(None, examples=["Large payment to a new account"])


def create(books, key, investigate=None, find_alerts=False):
    """`investigate(books, alert_id)` can be swapped in tests, so they never call a real AI."""
    import own_ai
    work, ai_ready = queue.Queue(), (own_ai.ready if investigate is None else lambda: True)
    investigate = investigate or own_ai.investigate
    lock = threading.Lock()

    def worker():  # one at a time: the free AI plans allow little per minute
        while (alert_id := work.get()) is not None:
            investigate(books, alert_id)

    new = threading.Event()

    def finder():
        import watch
        while True:
            new.wait()
            new.clear()
            try:
                watch.scan(books)
            except Exception as e:  # tried again when the next payments come
                print(f"looking for alerts: {type(e).__name__}: {e}")

    @asynccontextmanager
    async def life(app):
        books.stop_unfinished_jobs()
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        if find_alerts:
            threading.Thread(target=finder, daemon=True).start()
            new.set()
        yield
        work.put(None)

    header = APIKeyHeader(name="X-API-Key", auto_error=False)

    def allowed(given: Optional[str] = Depends(header)):
        if not given:
            raise HTTPException(401, "No API key was sent. On the /docs page, click Authorize and paste it. In code, send it in the X-API-Key header")
        if not hmac.compare_digest(given.strip().encode(), key.encode()):
            raise HTTPException(401, "That API key is not this server's key. To see the right one, run: python aml.py key")

    def linked(payment_id, hours):
        found = books.case(books.inside(payment_id), hours)
        return books.outside({"alerts_in_case": len(found), "accounts": sorted({a for x in found for a in (x["from"], x["to"])}), "alerts": found})

    app = FastAPI(title="AI payment investigator", version="1.0", description=__doc__.split("\n\n")[0], lifespan=life,
                  swagger_ui_parameters={"persistAuthorization": True})
    v1 = {"dependencies": [Depends(allowed)]}

    @app.exception_handler(LookupError)
    async def missing(_, e):
        return JSONResponse({"detail": str(e.args[0])}, 404)

    @app.exception_handler(Conflict)
    async def conflict(_, e):
        return JSONResponse({"detail": str(e)}, 409)

    @app.exception_handler(ValueError)
    async def bad(_, e):
        return JSONResponse({"detail": str(e)}, 422)

    @app.get("/health", tags=["Server"])
    def health():
        """Is the server up? Needs no key."""
        return {"status": "ok"}

    @app.post("/v1/payments", status_code=201, tags=["1. Send"], **v1)
    def add_payments(body: Payments):
        """Add payments, all or none. Sending the same payment twice is safe. If the server was started with --find-alerts,
        they are then checked, and any alerts show up in GET /v1/alerts a moment later."""
        done = books.add_payments([p.model_dump() for p in body.payments])
        new.set()
        return done

    @app.post("/v1/alerts", status_code=201, tags=["1. Send"], **v1)
    def add_alert(body: Alert):
        """Say that your system flagged a payment. Returns the case it belongs to."""
        books.add_alerts([body.model_dump()])
        return linked(body.payment_id, 24)

    @app.get("/v1/alerts", tags=["2. Investigate"], **v1)
    def list_alerts(limit: int = Query(20, ge=1, le=200), skip: int = Query(0, ge=0), newest: bool = False):
        """Your alerts, highest score first, or newest first."""
        packs = books.packs(newest)
        return books.outside({"total": len(packs), "alerts": [{**p["transaction"], "score": p["score"], "reason": p["reason"]} for p in packs[skip:skip + limit]]})

    @app.get("/v1/alerts/{payment_id}/case", tags=["2. Investigate"], **v1)
    def case(payment_id: str, hours: int = Query(24, ge=1, le=720)):
        """The alerts linked to this one through shared accounts."""
        return linked(payment_id, hours)

    @app.get("/v1/alerts/{payment_id}/evidence", tags=["2. Investigate"], **v1)
    def evidence(payment_id: str):
        """Both accounts' payments in the 24 hours before and after the alert, and in the same minute."""
        return books.outside(books.evidence(books.inside(payment_id)))

    @app.get("/v1/payments/{payment_id}/checks", tags=["2. Investigate"], **v1)
    def checks(payment_id: str):
        """Facts worked out by the small checks in checks/, each with the payments that show it. No AI."""
        return books.outside(checking.run(books, books.inside(payment_id)))

    @app.get("/v1/payments/{payment_id}/trail", tags=["2. Investigate"], **v1)
    def trail(payment_id: str, direction: Literal["forward", "backward"] = "forward", hours: int = Query(24, ge=1, le=168),
              steps: int = Query(3, ge=1, le=5)):
        """Where the money may have gone next, or come from. Links fit by time and amount: leads, not proof."""
        return books.outside(books.trace(books.inside(payment_id), direction, hours, steps))

    @app.get("/v1/accounts", tags=["2. Investigate"], **v1)
    def account(account: str):
        """Who an account pays and is paid by."""
        try:
            return books.outside(books.summary(account))
        except ValueError as e:
            raise HTTPException(404, str(e)) from None

    def shown(alert_id):
        job = books.job(alert_id)
        if job is None:
            raise LookupError("no investigation has been asked for on this alert")
        out = {"status": job["state"], "message": job["message"], "updated": job["updated"]}
        if job["result"]:
            r = json.loads(job["result"])
            out |= {"report": r["report"], "unverified": {k: v for k, v in r["self_check"]["final"].items() if v}, "review": r.get("review"), "checks": r.get("checks"),
                    "lookups": r["lookups"], "model": r["model"],
                    "note": "A draft written by AI. A person must check it and make the decision."}
        return books.outside(out)

    @app.post("/v1/alerts/{payment_id}/investigation", status_code=202, tags=["3. AI report"], **v1)
    def ask(payment_id: str, again: bool = False):
        """Ask the AI to investigate. This sends the payments around the alert to the AI service you set up. It takes minutes,
        so collect the report with GET. Asking twice does no harm; again=true starts over."""
        alert_id = books.inside(payment_id)
        books.evidence(alert_id)  # a clear answer now if there is no alert
        if not ai_ready():
            raise HTTPException(503, "No AI is set up. Save a Groq key as GROQ_API_KEY and start the server again")
        with lock:
            job = books.job(alert_id)
            if job is None or job["state"] in ("waiting", "failed") or (again and job["state"] == "done"):
                books.save_job(alert_id, "queued", progress=job["progress"] if job and job["state"] != "done" else None)
                work.put(alert_id)
        return shown(alert_id)

    @app.get("/v1/alerts/{payment_id}/investigation", tags=["3. AI report"], **v1)
    def report(payment_id: str):
        """The report, or how far the AI has got: queued, working, waiting, failed or done."""
        return shown(books.inside(payment_id))

    return app
