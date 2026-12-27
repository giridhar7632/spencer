"""Request-ID propagation and the access log (pure ASGI, no BaseHTTPMiddleware)."""

import json
import re
import time
import uuid

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID_HEADER = "x-request-id"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
log = structlog.get_logger("app.access")


def route_template(scope: Scope) -> str:
    """Route template such as /api/v1/transactions/{id}, never the raw path.

    FastAPI's included routers keep the leaf route's path without the include
    prefix, so the prefix is recovered from the actual request path.
    """
    route = scope.get("route")
    leaf = getattr(route, "path_format", None)
    if not leaf:
        return "unmatched"
    leaf_segments = [s for s in leaf.split("/") if s]
    actual_segments = [s for s in scope["path"].split("/") if s]
    prefix = actual_segments[: max(len(actual_segments) - len(leaf_segments), 0)]
    return "/" + "/".join([*prefix, *leaf_segments])


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = dict(scope["headers"]).get(REQUEST_ID_HEADER.encode(), b"").decode("latin-1")
        request_id = incoming if _VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id

        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        status_code = 500
        started = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = list(message.get("headers", []))
                headers.append((REQUEST_ID_HEADER.encode(), request_id.encode()))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            log.info(
                "request",
                method=scope["method"],
                route=route_template(scope),
                status=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            structlog.contextvars.clear_contextvars()


class BodyTooLargeError(Exception):
    pass


class BodySizeLimitMiddleware:
    """Rejects request bodies over a limit with a 413 problem, before the app reads them.

    A declared Content-Length is checked up front; a chunked body is counted as it streams in.
    `limits` maps a path prefix to its own limit (file uploads); everything else gets `default`.
    """

    def __init__(self, app: ASGIApp, default: int, limits: dict[str, int] | None = None) -> None:
        self.app = app
        self.default = default
        self.limits = sorted((limits or {}).items(), key=lambda kv: -len(kv[0]))

    def _limit(self, path: str) -> int:
        return next((n for prefix, n in self.limits if path.startswith(prefix)), self.default)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self._limit(scope["path"])
        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            await self._reject(scope, send, limit)
            return
        seen = 0
        too_large = False
        replaced = False

        async def counted_receive() -> Message:
            nonlocal seen, too_large
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    too_large = True
                    raise BodyTooLargeError()
            return message

        async def guarded_send(message: Message) -> None:
            # The app may turn the read error into its own response (FastAPI answers 400);
            # replace whatever it sends with the 413.
            nonlocal replaced
            if not too_large:
                await send(message)
            elif not replaced:
                replaced = True
                await self._reject(scope, send, limit)

        try:
            await self.app(scope, counted_receive, guarded_send)
        except BodyTooLargeError:
            if not replaced:
                await self._reject(scope, send, limit)

    async def _reject(self, scope: Scope, send: Send, limit: int) -> None:
        # Same shape as app.core.errors.problem_response (no Request object exists yet here).
        body = {
            "type": "https://spencer.app/problems/request-too-large",
            "title": "Request body is too large",
            "status": 413,
            "code": "REQUEST_TOO_LARGE",
            "retryable": False,
            "request_id": scope.get("state", {}).get("request_id"),
            "max_bytes": limit,
        }
        payload = json.dumps(body).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/problem+json"),
                    (b"content-length", str(len(payload)).encode()),
                    (b"connection", b"close"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": payload})
