import logging
import time
import uuid

from fastapi import Depends, FastAPI, Request
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from godseye.alerts.router import router as alerts_router
from godseye.audit.router import router as audit_router
from godseye.auth.router import router as auth_router
from godseye.cameras.router import router as cameras_router
from godseye.core import errors
from godseye.core import logging as app_logging
from godseye.core.config import get_settings
from godseye.core.db import get_db
from godseye.core.errors import ApiError
from godseye.dashboard import Dashboard
from godseye.footage.router import router as footage_router
from godseye.incidents.router import router as incidents_router
from godseye.people.router import router as people_router
from godseye.sites.plans import router as plans_router
from godseye.sites.router import router as sites_router
from godseye.streams.router import router as streams_router

log = logging.getLogger("godseye.access")


class RequestContext:
    """Give each request an id, security headers and one access-log line."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id = str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        token = app_logging.request_id_var.set(request_id)
        started, status = time.perf_counter(), 500

        async def wrapped(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] = [
                    *message.get("headers", []),
                    (b"x-request-id", request_id.encode()),
                    (b"x-content-type-options", b"nosniff"),
                ]
                if not scope["path"].startswith("/_next/static/"):  # names include a hash
                    message["headers"].append((b"cache-control", b"no-store"))
            await send(message)

        try:
            await self.app(scope, receive, wrapped)
        finally:
            # The path only: query strings can hold personal data.
            log.info(
                "request",
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status,
                    "ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            app_logging.request_id_var.reset(token)


def create_app() -> FastAPI:
    app_logging.configure(get_settings().log_level)
    app = FastAPI(title="TRINETRA API", version="0.1.0")
    errors.install(app)
    app.add_middleware(RequestContext)
    routers = (
        auth_router,
        sites_router,
        cameras_router,
        people_router,
        plans_router,
        alerts_router,
        incidents_router,
        footage_router,
        streams_router,
        audit_router,
    )
    for router in routers:
        app.include_router(router)

    @app.get("/health/live", tags=["health"])
    def live():
        return {"status": "ok"}

    @app.get("/health/ready", tags=["health"])
    def ready(request: Request, db: Session = Depends(get_db)):
        try:
            db.execute(text("SELECT 1 FROM alembic_version"))
        except OperationalError as exc:
            raise ApiError(503, "database_unavailable", "Database is not reachable") from exc
        return {"status": "ok"}

    if web_dir := get_settings().web_dir:
        app.mount("/", Dashboard(web_dir))
    return app
