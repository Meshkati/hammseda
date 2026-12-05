"""Request body size limit, enforced while the body is still arriving.

Caddy already caps bodies (deploy/Caddyfile), but the app must not depend on
it: Starlette writes a multipart upload to a temporary file before the
endpoint runs, so without this cap a direct request to the app could fill the
disk before the endpoint's own size check ever sees the file.
"""
from __future__ import annotations

from fastapi import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

TOO_LARGE = "فایل صدا بیش از حد بزرگ است."


class BodySizeLimit:
    """Refuse requests whose body is larger than max_bytes with 413.

    A declared Content-Length over the limit is refused before reading
    anything; a body sent without one (chunked) is cut off as soon as the
    bytes received pass the limit.
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None:
            try:
                too_large = int(declared) > self.max_bytes
            except ValueError:
                await JSONResponse({"detail": "Content-Length نامعتبر است."}, 400)(scope, receive, send)
                return
            if too_large:
                await JSONResponse({"detail": TOO_LARGE}, 413)(scope, receive, send)
                return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise HTTPException(413, TOO_LARGE)
            return message

        await self.app(scope, limited_receive, send)
