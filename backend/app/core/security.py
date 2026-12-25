"""Supabase JWT verification against the project's published JWKS.

Only asymmetric algorithms are accepted. HS256 and `none` are refused so a forged token cannot
be made valid by "signing" it with a public key (algorithm confusion).
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, ClassVar

import httpx
import jwt
import structlog
from jwt import PyJWK

from app.core.config import Settings
from app.core.errors import AppError, UnauthorizedError

log = structlog.get_logger(__name__)

ALLOWED_ALGORITHMS = frozenset({"RS256", "ES256", "EdDSA"})
CLOCK_SKEW_LEEWAY_SECONDS = 10
MAX_SUBJECT_LENGTH = 128

JwksFetcher = Callable[[], Awaitable[dict[str, Any]]]


class AuthRequiredError(UnauthorizedError):
    code = "AUTH_REQUIRED"
    title = "Authentication required"


class InvalidTokenError(UnauthorizedError):
    code = "AUTH_INVALID_TOKEN"
    title = "Invalid access token"


class TokenExpiredError(UnauthorizedError):
    code = "AUTH_TOKEN_EXPIRED"
    title = "Access token expired"


class AuthUnavailableError(AppError):
    """Signing keys could not be loaded. The client should retry; the token is not at fault."""

    status_code = 503
    code = "AUTH_UNAVAILABLE"
    title = "Authentication service unavailable"
    retryable = True
    headers: ClassVar[dict[str, str]] = {"Retry-After": "5"}


@dataclass(frozen=True, slots=True)
class TokenClaims:
    subject: str
    email: str | None


def http_jwks_fetcher(url: str, timeout: float) -> JwksFetcher:
    async def fetch() -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url)
            response.raise_for_status()
            body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("keys"), list):
            raise ValueError("malformed JWKS document")
        return body

    return fetch


class TokenVerifier:
    def __init__(
        self,
        settings: Settings,
        fetcher: JwksFetcher | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._audience = settings.jwt_audience
        self._issuer = settings.effective_jwt_issuer
        self._ttl = settings.jwks_cache_ttl_seconds
        self._min_refetch = settings.jwks_min_refetch_seconds
        self._fetch = fetcher or http_jwks_fetcher(
            settings.effective_jwks_url, settings.jwks_fetch_timeout_seconds
        )
        self._clock = clock
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at: float | None = None
        self._last_attempt: float | None = None
        self._lock = asyncio.Lock()

    async def verify(self, token: str) -> TokenClaims:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise InvalidTokenError("Malformed token") from exc

        algorithm = header.get("alg")
        kid = header.get("kid")
        if algorithm not in ALLOWED_ALGORITHMS:
            raise InvalidTokenError("Unsupported signing algorithm")
        if not isinstance(kid, str) or not kid:
            raise InvalidTokenError("Token has no key id")

        key = await self._key_for(kid)
        if key.algorithm_name != algorithm:
            raise InvalidTokenError("Key does not match token algorithm")

        try:
            payload = jwt.decode(
                token,
                key.key,
                algorithms=[algorithm],
                audience=self._audience,
                issuer=self._issuer,
                leeway=CLOCK_SKEW_LEEWAY_SECONDS,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise TokenExpiredError() from exc
        except jwt.PyJWTError as exc:
            raise InvalidTokenError() from exc

        subject = payload.get("sub")
        if not isinstance(subject, str) or not subject or len(subject) > MAX_SUBJECT_LENGTH:
            raise InvalidTokenError("Token subject is invalid")
        email = payload.get("email")
        return TokenClaims(subject=subject, email=email if isinstance(email, str) else None)

    def _is_fresh(self) -> bool:
        return self._fetched_at is not None and self._clock() - self._fetched_at < self._ttl

    async def _key_for(self, kid: str) -> PyJWK:
        key = self._keys.get(kid)
        if key is not None and self._is_fresh():
            return key
        async with self._lock:
            # Another request may have refreshed while we waited for the lock.
            key = self._keys.get(kid)
            if key is not None and self._is_fresh():
                return key
            may_fetch = (
                self._last_attempt is None
                or self._clock() - self._last_attempt >= self._min_refetch
            )
            if may_fetch:
                await self._refresh()
            elif not self._keys:
                raise AuthUnavailableError()
            key = self._keys.get(kid)
        if key is None:
            raise InvalidTokenError("Unknown signing key")
        return key

    async def _refresh(self) -> None:
        self._last_attempt = self._clock()
        try:
            document = await self._fetch()
            keys: dict[str, PyJWK] = {}
            for raw in document["keys"]:
                kid = raw.get("kid")
                if not isinstance(kid, str) or raw.get("use", "sig") != "sig":
                    continue
                try:
                    keys[kid] = PyJWK(raw)
                except jwt.PyJWTError:
                    log.warning("jwks_key_skipped")
        except Exception as exc:
            log.warning("jwks_refresh_failed", error_type=type(exc).__name__)
            if not self._keys:
                raise AuthUnavailableError() from exc
            return  # keep serving the stale key set rather than rejecting everyone
        self._keys = keys
        self._fetched_at = self._clock()
