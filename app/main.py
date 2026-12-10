"""Night Watch service: GET /health, POST /decide (Problem Statement §5, §8).

Run with ONE worker process: all night state lives in memory.
  uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1
"""
import json
import logging

from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from .facts_api import MONEY
from .session import Session
from .validate import Invalid, validate_event

log = logging.getLogger("nightwatch")
SESSIONS = {}


def err(status, code):
    return JSONResponse({"error": code}, status_code=status)


async def health(request):
    return JSONResponse({"status": "ok"})


async def decide(request):
    raw = await request.body()
    try:
        ev = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return err(400, "MALFORMED_JSON")
    if not isinstance(ev, dict):
        return err(400, "MALFORMED_JSON")
    try:
        validate_event(ev)
    except Invalid as e:
        return err(400, e.code)

    sid = ev["session_id"]
    s = SESSIONS.get(sid)
    if s is None:
        if ev["type"] != "SESSION_START":
            return err(400, "UNKNOWN_SESSION")
        s = SESSIONS[sid] = Session(sid, ev["config"])

    if ev["type"] in MONEY:
        if not s.ledger.has_account(ev["account_id"]):
            return err(400, "UNKNOWN_ACCOUNT")
        if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL" \
                and not s.ledger.has_account(ev["counterparty"]["account_id"]):
            return err(400, "UNKNOWN_ACCOUNT")

    status, body = await s.deliver(ev)
    return JSONResponse(body, status_code=status)


app = Starlette(routes=[
    Route("/health", health, methods=["GET"]),
    Route("/decide", decide, methods=["POST"]),
])
