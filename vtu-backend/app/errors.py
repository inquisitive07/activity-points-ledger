"""Unhandled-error responses that the browser can read (pure ASGI middleware).

Starlette turns an unhandled exception into a 500 in its outermost ServerErrorMiddleware, which runs OUTSIDE the
CORS middleware, so that 500 carries no Access-Control-Allow-Origin header. The browser then refuses to let the
page read it and fetch() fails as if the network were down: the frontend could only say "Cannot reach the server"
while /health answered fine. Installed inside CORSMiddleware, this guard answers with a JSON 500 instead, so CORS
headers are added and the page shows a real server error with a retry. The response carries a reference that is
also logged (no internal details are sent). Like Starlette's own handler, the exception is re-raised after the
response, so the server still logs its traceback and tests still see it.
"""
import logging
import uuid

from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from app import schema_status

log = logging.getLogger("app.errors")


def _detail(exc: Exception, ref: str) -> str:
    if isinstance(exc, SQLAlchemyError):
        drift = schema_status.drift_message()
        if drift:
            return f"{drift} (reference {ref})"
        return f"The server could not complete a database operation (reference {ref}). Check the API logs."
    return f"The server had an unexpected problem (reference {ref}). Check the API logs."


class UnhandledErrors:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = False

        async def tracking_send(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:  # noqa: BLE001 - the last line of defence for every route
            if not started:                 # once part of a response is sent, nothing better can be done
                ref = uuid.uuid4().hex[:12]
                log.error("Unhandled error (reference %s) on %s %s: %r", ref, scope.get("method"), scope.get("path"),
                          exc)
                await JSONResponse({"detail": _detail(exc, ref)}, status_code=500)(scope, receive, send)
            raise
