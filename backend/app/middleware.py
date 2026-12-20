from __future__ import annotations

import time
import uuid
from collections import defaultdict

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from .config import get_settings


class CorrelationAndSecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        cid = request.headers.get("x-correlation-id") or uuid.uuid4().hex
        request.state.correlation_id = cid[:64]
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = request.state.correlation_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
        if get_settings().cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response


def client_ip(request: Request) -> str:
    """Client address as seen by the edge proxy (Traefik sets X-Real-Ip and X-Forwarded-For)."""
    return (request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            or (request.client.host if request.client else "unknown"))


class RateLimit(BaseHTTPMiddleware):
    """Fixed one-minute window per client IP; Redis-backed with an in-process fallback."""

    def __init__(self, app):
        super().__init__(app)
        self._local: dict[str, list] = defaultdict(lambda: [0, 0.0])
        self._redis = None
        try:
            import redis

            self._redis = redis.Redis.from_url(get_settings().redis_url, socket_timeout=1)
        except Exception:  # noqa: BLE001
            self._redis = None

    def _hit(self, key: str) -> int:
        window = int(time.time() // 60)
        if self._redis is not None:
            try:
                k = f"asf:rl:{key}:{window}"
                n = self._redis.incr(k)
                if n == 1:
                    self._redis.expire(k, 70)
                return int(n)
            except Exception:  # noqa: BLE001
                pass
        slot = self._local[key]
        if slot[1] != window:
            slot[0], slot[1] = 0, window
        slot[0] += 1
        return slot[0]

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not path.startswith("/api/") or path.endswith(("/healthz", "/readyz")):
            return await call_next(request)
        s = get_settings()
        ip = client_ip(request)
        is_auth = "/auth/" in path and request.method == "POST"
        limit = s.rate_limit_auth if is_auth else s.rate_limit_api
        n = self._hit(f"{'auth' if is_auth else 'api'}:{ip}")
        if n > limit:
            return JSONResponse({"detail": "Too many requests. Try again shortly."}, status_code=429,
                                headers={"Retry-After": "60"})
        return await call_next(request)
