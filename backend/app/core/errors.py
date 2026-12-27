"""RFC 9457 problem+json error handling with stable machine-readable codes."""

from typing import Any, ClassVar

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_JSON = "application/problem+json"
log = structlog.get_logger(__name__)


class AppError(Exception):
    """Base domain error. ``code`` is stable and is what clients switch on."""

    status_code = 400
    code = "BAD_REQUEST"
    title = "Bad request"
    retryable = False
    headers: ClassVar[dict[str, str]] = {}

    def __init__(self, detail: str | None = None, **extra: Any) -> None:
        super().__init__(detail or self.title)
        self.detail = detail or self.title
        self.extra = extra
        # Per-instance headers (e.g. a computed Retry-After), added to the class-level ones.
        self.extra_headers: dict[str, str] = {}


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"
    title = "Resource not found"


class ConflictError(AppError):
    status_code = 409
    code = "CONFLICT"
    title = "Conflict"


class UnauthorizedError(AppError):
    status_code = 401
    code = "UNAUTHORIZED"
    title = "Authentication required"
    headers: ClassVar[dict[str, str]] = {"WWW-Authenticate": "Bearer"}


class UnprocessableError(AppError):
    """Well-formed request that breaks a business rule. Subclasses carry specific codes."""

    status_code = 422
    code = "UNPROCESSABLE"
    title = "Request breaks a business rule"


class DuplicateNameError(ConflictError):
    """Name already used by another live record. Sync uses `existing_id` to remap local ids."""

    code = "DUPLICATE_NAME"
    title = "Name already in use"


class IdInUseError(ConflictError):
    code = "ID_IN_USE"
    title = "Id is already used by another record"


class ForbiddenError(AppError):
    status_code = 403
    code = "FORBIDDEN"
    title = "Forbidden"


def problem_response(
    request: Request,
    *,
    status: int,
    code: str,
    title: str,
    detail: str | None = None,
    retryable: bool = False,
    extra: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": f"https://spencer.app/problems/{code.lower().replace('_', '-')}",
        "title": title,
        "status": status,
        "code": code,
        "retryable": retryable,
        "request_id": getattr(request.state, "request_id", None),
    }
    if detail:
        body["detail"] = detail
    if extra:
        body.update(extra)
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON, headers=headers)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        return problem_response(
            request,
            status=exc.status_code,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
            retryable=exc.retryable,
            extra=exc.extra,
            headers={**exc.headers, **exc.extra_headers} or None,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}
        return problem_response(
            request,
            status=exc.status_code,
            code=code.get(exc.status_code, f"HTTP_{exc.status_code}"),
            title=str(exc.detail),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Deliberately omit the submitted input: it can contain amounts and notes.
        errors = [
            {"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
            for e in exc.errors()
        ]
        return problem_response(
            request,
            status=422,
            code="VALIDATION_ERROR",
            title="Request validation failed",
            extra={"errors": errors},
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled_exception", error_type=type(exc).__name__, exc_info=exc)
        return problem_response(
            request,
            status=500,
            code="INTERNAL_ERROR",
            title="Internal server error",
        )
