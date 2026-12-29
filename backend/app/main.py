from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from . import __version__
from .config import get_settings
from .db import SessionLocal
from .logging_setup import configure_logging
from .middleware import CorrelationAndSecurityHeaders, RateLimit
from .routers import (
    admin,
    approvals,
    auth,
    dashboard,
    execution,
    integrations,
    mobile,
    previews,
    projects,
    quotes,
)

configure_logging()
log = logging.getLogger("asf.api")
settings = get_settings()

app = FastAPI(
    title="Autonomous Solutions Factory API",
    version=__version__,
    openapi_url="/api/v1/openapi.json",
    docs_url="/api/v1/docs",
    redoc_url=None,
)
app.add_middleware(RateLimit)
app.add_middleware(CorrelationAndSecurityHeaders)
if settings.cors_origins:
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                       allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

API = "/api/v1"
for r in (auth.router, projects.router, execution.router, approvals.router, integrations.router, admin.router,
          dashboard.router, mobile.router, previews.router, quotes.router):
    app.include_router(r, prefix=API)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("api.unhandled", extra={"path": request.url.path,
                                          "correlation_id": getattr(request.state, "correlation_id", "")})
    return JSONResponse({"detail": "Internal error", "correlation_id": getattr(request.state, "correlation_id", "")},
                        status_code=500)


@app.get(f"{API}/healthz", tags=["system"])
def healthz():
    return {"status": "ok", "version": __version__}


@app.get(f"{API}/readyz", tags=["system"])
def readyz():
    checks = {}
    try:
        with SessionLocal() as db:
            db.execute(text("select 1"))
        checks["database"] = "ok"
    except Exception as e:  # noqa: BLE001
        checks["database"] = f"error: {type(e).__name__}"
    try:
        import redis

        redis.Redis.from_url(settings.redis_url, socket_timeout=2).ping()
        checks["redis"] = "ok"
    except Exception as e:  # noqa: BLE001
        checks["redis"] = f"error: {type(e).__name__}"
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse({"status": "ok" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503)
