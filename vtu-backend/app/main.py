import logging
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import schema_status
from app.bodylimit import BodySizeLimit
from app.config import settings
from app.db import SessionLocal, get_db
from app.errors import UnhandledErrors
from app.ocr import get_extractor
from app.routers import (audit_log, auth, claims, departments, documents, events, ledger, ocr, reports,
                         student_import, students)

if settings.jwt_secret == "change-me-in-production" or len(settings.jwt_secret) < 32:
    logging.getLogger("app").warning("JWT_SECRET is the default or shorter than 32 characters; "
                                     "set a long random value outside local development.")


@asynccontextmanager
async def lifespan(_app):
    # Say loudly, at every (re)start, when the code expects a newer schema than the database has.
    try:
        with SessionLocal() as db:
            message = schema_status.drift_message(schema_status.check(db))
        if message:
            logging.getLogger("app").error(message)
    except Exception as exc:  # noqa: BLE001 - the database may still be starting; /health reports it later
        logging.getLogger("app").warning("Could not check the database schema at startup: %s", exc)
    if settings.ocr_preload:
        threading.Thread(target=get_extractor().warm_up, name="ocr-preload", daemon=True).start()
    yield


app = FastAPI(title="RVCE Activity Points Ledger API", lifespan=lifespan)
# Middleware added earlier sits further inside. BodySizeLimit is inside CORS: a 413 still carries the CORS headers
# the browser needs to read it.
app.add_middleware(BodySizeLimit)        # refuses oversized bodies while they stream in
# Inside CORS too: an unhandled exception becomes a JSON 500 that the browser can read (app/errors.py), instead of a
# header-less 500 that the frontend can only report as "Cannot reach the server".
app.add_middleware(UnhandledErrors)
# Only the configured origins (CORS_ORIGINS). The JWT travels in the Authorization header, never in a cookie, so
# credentials (cookies) are not allowed. Content-Disposition is exposed so the frontend can read download names.
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_credentials=False,
                   allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
                   allow_headers=["Authorization", "Content-Type"],
                   expose_headers=["Content-Disposition", "X-Evidence"], max_age=600)
app.include_router(auth.router)
app.include_router(student_import.router)    # before /students/{usn}
app.include_router(students.router)
app.include_router(departments.router)
app.include_router(events.router)
app.include_router(claims.router)
app.include_router(documents.router)
app.include_router(ledger.router)
app.include_router(ocr.router)
app.include_router(audit_log.router)
app.include_router(reports.router)


@app.get("/health")
def health(db: Session = Depends(get_db)):
    """200 only when the database answers AND is migrated to the revision this code expects; 503 otherwise."""
    db.execute(text("SELECT 1"))
    state = schema_status.check(db)
    if not state["up_to_date"]:
        return JSONResponse({"status": "schema_out_of_date", **state, "detail": schema_status.drift_message(state)},
                            status_code=503)
    return {"status": "ok", **state}
