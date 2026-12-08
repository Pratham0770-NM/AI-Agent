from collections import OrderedDict, deque
import math
import threading
import time

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


_RATE_LIMITS = {
    ("POST", "/auth/login"): (10, 60),
    ("POST", "/auth/register"): (10, 60),
    ("POST", "/chat"): (30, 60),
    ("POST", "/chat/stream"): (30, 60),
    ("POST", "/pdf/upload"): (10, 60),
}
_DEFAULT_LIMIT = (120, 60)
_MAX_CLIENT_BUCKETS = 10_000


class RequestRateLimiter:
    def __init__(self) -> None:
        self._requests: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def check(
        self,
        client_ip: str,
        bucket: str,
        limit: int,
        window_seconds: int,
    ) -> int | None:
        now = time.monotonic()
        cutoff = now - window_seconds
        key = (client_ip, bucket)

        with self._lock:
            requests = self._requests.get(key)
            if requests is None:
                requests = deque()
                self._requests[key] = requests
            else:
                while requests and requests[0] <= cutoff:
                    requests.popleft()

            if len(requests) >= limit:
                retry_after = math.ceil(window_seconds - (now - requests[0]))
                self._requests.move_to_end(key)
                return max(retry_after, 1)

            requests.append(now)
            self._requests.move_to_end(key)
            while len(self._requests) > _MAX_CLIENT_BUCKETS:
                self._requests.popitem(last=False)

        return None

    def clear(self) -> None:
        with self._lock:
            self._requests.clear()


request_rate_limiter = RequestRateLimiter()


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if scope["type"] != "http" or scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET")
        path = scope.get("path", "/")
        limit, window_seconds = _RATE_LIMITS.get((method, path), _DEFAULT_LIMIT)
        bucket = path if (method, path) in _RATE_LIMITS else "default"
        client = scope.get("client")
        client_ip = client[0] if client else "unknown"

        retry_after = request_rate_limiter.check(
            client_ip,
            bucket,
            limit,
            window_seconds,
        )
        if retry_after is not None:
            response = JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please retry later."},
                headers={"Retry-After": str(retry_after)},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
