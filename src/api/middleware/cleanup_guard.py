"""Maintenance protection for mutating HTTP requests."""

import sys

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from api.services.batch_cleanup_control import writer_guard

SAFE_METHODS = frozenset({
    "GET", "HEAD", "OPTIONS",
})


class CleanupGuardMiddleware:

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):

        if (
            scope["type"] != "http"
            or scope["method"] in SAFE_METHODS
            or (
                scope["method"] == "POST"
                and scope["path"] == "/api/v1/batches/reset-all"
            )
        ):
            await self.app(scope, receive, send)
            return

        guard = writer_guard()

        try:
            await run_in_threadpool(guard.__enter__)

        except (RuntimeError, SQLAlchemyError):
            response = JSONResponse(
                status_code=503,
                content={
                    "detail": (
                        "Writes temporarily unavailable"
                    )
                },
                headers={"Retry-After": "5"},
            )

            await response(scope, receive, send)
            return

        try:
            await self.app(scope, receive, send)

        finally:
            exc_info = sys.exc_info()

            await run_in_threadpool(
                guard.__exit__, *exc_info
            )
