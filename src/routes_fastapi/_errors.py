"""Turning a refusal or a failure into a response: the one place, for every route."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..services.errors import ServiceError
from ..utils.logging_config import get_logger, sanitize_log_value

logger = get_logger(__name__)


def answer_errors(app: FastAPI) -> None:
    """Answer a ``ServiceError`` with its status and message, and anything else with a 500.

    Call it before adding any other middleware: the innermost one answers inside those that
    add security headers and a request id. Starlette's own handler for ``Exception`` runs
    outside them, so its 500 carries neither.
    """
    app.add_exception_handler(ServiceError, _refuse)
    app.add_middleware(_UnexpectedErrors)


def _refuse(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ServiceError):
        raise AssertionError("registered for ServiceError only")
    return JSONResponse({"success": False, "message": exc.message}, status_code=exc.status_code)


class _UnexpectedErrors:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        started = False

        async def _send(message: Message) -> None:
            nonlocal started
            started = True
            await send(message)

        try:
            await self.app(scope, receive, _send)
        except Exception:
            if scope["type"] != "http" or started:
                raise
            logger.exception("%s %s failed", scope["method"], sanitize_log_value(scope["path"]))
            response = JSONResponse({"success": False, "message": "Internal server error"}, status_code=500)
            await response(scope, receive, send)
