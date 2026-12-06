from starlette.responses import JSONResponse


class _PdfRequestTooLarge(Exception):
    pass


class PdfUploadSizeLimitMiddleware:
    def __init__(self, app, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope, receive, send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") != "POST"
            or scope.get("path") != "/pdf/upload"
        ):
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length")
        if content_length:
            try:
                declared_length = int(content_length)
            except ValueError:
                response = JSONResponse(
                    status_code=400,
                    content={"detail": "Invalid Content-Length header."},
                )
                await response(scope, receive, send)
                return
            if declared_length > self.max_body_bytes:
                response = JSONResponse(
                    status_code=413,
                    content={"detail": "PDF upload request is too large. PDF files must be 10 MB or smaller."},
                )
                await response(scope, receive, send)
                return

        received_bytes = 0

        async def limited_receive():
            nonlocal received_bytes
            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > self.max_body_bytes:
                    raise _PdfRequestTooLarge
            return message

        try:
            await self.app(scope, limited_receive, send)
        except _PdfRequestTooLarge:
            response = JSONResponse(
                status_code=413,
                content={"detail": "PDF upload request is too large. PDF files must be 10 MB or smaller."},
            )
            await response(scope, receive, send)
