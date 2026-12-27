from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.ratelimit import RateLimiter
from app.core.security import AuthRequiredError, TokenVerifier
from app.modules.users.service import CurrentUser, UserService

# auto_error=False so a missing/odd header becomes our problem+json 401, not FastAPI's default.
_bearer = HTTPBearer(auto_error=False, description="Supabase access token")


def get_token_verifier(request: Request) -> TokenVerifier:
    verifier: TokenVerifier = request.app.state.token_verifier
    return verifier


def get_rate_limiter(request: Request) -> RateLimiter:
    limiter: RateLimiter = request.app.state.rate_limiter
    return limiter


async def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    verifier: Annotated[TokenVerifier, Depends(get_token_verifier)],
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CurrentUser:
    """Authenticate the request. The user id always comes from here, never from a request body.
    Every authenticated route is also rate limited per user here (429 RATE_LIMITED)."""
    if credentials is None:
        raise AuthRequiredError()
    claims = await verifier.verify(credentials.credentials)
    limiter.check(claims.subject)  # before touching the database
    return await UserService(session).resolve(claims)


AuthenticatedUser = Annotated[CurrentUser, Depends(current_user)]
