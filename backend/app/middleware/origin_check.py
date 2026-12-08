from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class SameSiteOriginMiddleware:
    def __init__(self, app: ASGIApp, allowed_origins: set[str]) -> None:
        self.app = app
        self.allowed_origins = allowed_origins

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        origin = dict(scope.get("headers", [])).get(b"origin")
        if (
            scope["type"] == "http"
            and scope.get("method") in _STATE_CHANGING_METHODS
            and origin is not None
        ):
            try:
                request_origin = origin.decode("ascii")
            except UnicodeDecodeError:
                request_origin = ""
            if request_origin not in self.allowed_origins:
                response = JSONResponse(
                    status_code=403,
                    content={"detail": "This request origin is not allowed."},
                )
                await response(scope, receive, send)
                return

        await self.app(scope, receive, send)
