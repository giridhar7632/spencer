"""Request-ID propagation and the access log (pure ASGI, no BaseHTTPMiddleware)."""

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
