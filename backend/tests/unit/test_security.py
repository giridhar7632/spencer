import asyncio
import base64
import json

import jwt
import pytest

from app.core.security import (
    AuthUnavailableError,
    InvalidTokenError,
    TokenExpiredError,
    TokenVerifier,
)
from tests.conftest import make_settings
from tests.jwt_factory import AUDIENCE, ISSUER, JwtFactory


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def build(factory: JwtFactory, clock: FakeClock | None = None, **settings: object) -> TokenVerifier:
    cfg = make_settings(supabase_url="https://test.supabase.co", **settings)
    return TokenVerifier(cfg, fetcher=factory.fetcher, clock=clock or FakeClock())


@pytest.fixture(scope="module")
def factory() -> JwtFactory:
    return JwtFactory()


@pytest.fixture(autouse=True)
def _reset(factory: JwtFactory) -> None:
    factory.reset()


@pytest.mark.parametrize("kid", ["ec-1", "rsa-1"])
async def test_valid_token_returns_subject_and_email(factory: JwtFactory, kid: str) -> None:
    claims = await build(factory).verify(factory.token("u-1", email="x@y.z", kid=kid))
    assert (claims.subject, claims.email) == ("u-1", "x@y.z")


async def test_email_is_optional(factory: JwtFactory) -> None:
    claims = await build(factory).verify(factory.token("u-1", email=None))
    assert claims.email is None


async def test_expired_token(factory: JwtFactory) -> None:
    with pytest.raises(TokenExpiredError):
        await build(factory).verify(factory.token(expires_in=-60))


async def test_small_clock_skew_is_tolerated(factory: JwtFactory) -> None:
    await build(factory).verify(factory.token(expires_in=-5))


@pytest.mark.parametrize(
    "overrides",
    [
        {"audience": "anon"},
        {"issuer": "https://evil.example/auth/v1"},
        {"audience": None},
        {"issuer": None},
        {"drop": ("exp",)},
        {"drop": ("sub",)},
        {"extra": {"sub": ""}},
        {"extra": {"sub": "x" * 129}},
    ],
)
async def test_bad_claims_are_rejected(factory: JwtFactory, overrides: dict[str, object]) -> None:
    with pytest.raises(InvalidTokenError):
        await build(factory).verify(factory.token(**overrides))  # type: ignore[arg-type]


@pytest.mark.parametrize("token", ["", "abc", "a.b.c", "a.b", "....", "Bearer x"])
async def test_malformed_tokens(factory: JwtFactory, token: str) -> None:
    with pytest.raises(InvalidTokenError):
        await build(factory).verify(token)


def _b64(data: dict[str, object]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


async def test_alg_none_is_rejected(factory: JwtFactory) -> None:
    body = {"sub": "u", "aud": AUDIENCE, "iss": ISSUER, "exp": 9999999999}
    token = f"{_b64({'alg': 'none', 'kid': 'ec-1'})}.{_b64(body)}."
    with pytest.raises(InvalidTokenError):
        await build(factory).verify(token)


async def test_hs256_is_rejected_even_with_a_known_kid(factory: JwtFactory) -> None:
    body = {"sub": "u", "aud": AUDIENCE, "iss": ISSUER, "exp": 9999999999}
    token = jwt.encode(
        body, "a-shared-secret-of-32-bytes-or-more!!", "HS256", headers={"kid": "ec-1"}
    )
    with pytest.raises(InvalidTokenError):
        await build(factory).verify(token)


async def test_token_without_kid_is_rejected(factory: JwtFactory) -> None:
    key = factory.keys["ec-1"]
    token = jwt.encode(
        {"sub": "u", "aud": AUDIENCE, "iss": ISSUER, "exp": 9999999999}, key.private, "ES256"
    )
    with pytest.raises(InvalidTokenError):
        await build(factory).verify(token)


async def test_forged_signature_with_known_kid(factory: JwtFactory) -> None:
    attacker = JwtFactory().keys["ec-1"]  # different private key, same kid "ec-1"
    with pytest.raises(InvalidTokenError):
        await build(factory).verify(factory.token(key=attacker))


async def test_tampered_payload(factory: JwtFactory) -> None:
    head, _body, sig = factory.token("victim").split(".")
    forged_body = _b64({"sub": "admin", "aud": AUDIENCE, "iss": ISSUER, "exp": 9999999999})
    with pytest.raises(InvalidTokenError):
        await build(factory).verify(f"{head}.{forged_body}.{sig}")


async def test_header_algorithm_must_match_the_key_type(factory: JwtFactory) -> None:
    rsa_token = factory.token(kid="rsa-1")
    head, body, sig = rsa_token.split(".")
    lying_head = _b64({"alg": "ES256", "kid": "rsa-1", "typ": "JWT"})
    with pytest.raises(InvalidTokenError):
        await build(factory).verify(f"{lying_head}.{body}.{sig}")
    assert head  # silence unused


async def test_keys_are_cached_within_ttl(factory: JwtFactory) -> None:
    verifier = build(factory)
    for _ in range(5):
        await verifier.verify(factory.token())
    assert factory.fetch_count == 1


async def test_keys_are_refetched_after_ttl(factory: JwtFactory) -> None:
    clock = FakeClock()
    verifier = build(factory, clock, jwks_cache_ttl_seconds=600)
    await verifier.verify(factory.token())
    clock.now += 601
    await verifier.verify(factory.token())
    assert factory.fetch_count == 2


async def test_unknown_kid_triggers_refetch_and_picks_up_rotated_key(factory: JwtFactory) -> None:
    clock = FakeClock()
    verifier = build(factory, clock, jwks_min_refetch_seconds=30)
    await verifier.verify(factory.token())
    new_key = factory.rotate()
    clock.now += 31
    claims = await verifier.verify(factory.token("u-2", key=new_key))
    assert claims.subject == "u-2"
    assert factory.fetch_count == 2


async def test_unknown_kid_refetch_is_rate_limited(factory: JwtFactory) -> None:
    clock = FakeClock()
    verifier = build(factory, clock, jwks_min_refetch_seconds=30)
    await verifier.verify(factory.token())
    stranger = JwtFactory().rotate()
    for _ in range(10):
        with pytest.raises(InvalidTokenError):
            await verifier.verify(factory.token(key=stranger))
    assert factory.fetch_count <= 2  # initial load + at most one refetch inside the window


async def test_retired_key_stops_working_after_rotation(factory: JwtFactory) -> None:
    clock = FakeClock()
    verifier = build(factory, clock, jwks_cache_ttl_seconds=60)
    old_token = factory.token(kid="ec-1")
    await verifier.verify(old_token)
    factory.rotate(keep_old=False)
    clock.now += 61
    with pytest.raises(InvalidTokenError):
        await verifier.verify(old_token)


async def test_concurrent_cold_start_fetches_once(factory: JwtFactory) -> None:
    verifier = build(factory)
    token = factory.token()
    await asyncio.gather(*(verifier.verify(token) for _ in range(25)))
    assert factory.fetch_count == 1


async def test_jwks_down_with_cold_cache_is_unavailable_not_invalid(factory: JwtFactory) -> None:
    factory.fail_fetch = True
    with pytest.raises(AuthUnavailableError) as info:
        await build(factory).verify(factory.token())
    assert info.value.retryable is True
    assert info.value.status_code == 503


async def test_jwks_down_keeps_serving_with_stale_keys(factory: JwtFactory) -> None:
    clock = FakeClock()
    verifier = build(factory, clock, jwks_cache_ttl_seconds=60)
    await verifier.verify(factory.token())
    factory.fail_fetch = True
    clock.now += 120
    claims = await verifier.verify(factory.token("u-3"))
    assert claims.subject == "u-3"


async def test_cold_cache_failure_is_not_cached_forever(factory: JwtFactory) -> None:
    clock = FakeClock()
    verifier = build(factory, clock, jwks_min_refetch_seconds=30)
    factory.fail_fetch = True
    with pytest.raises(AuthUnavailableError):
        await verifier.verify(factory.token())
    with pytest.raises(AuthUnavailableError):  # inside the window: no hammering
        await verifier.verify(factory.token())
    assert factory.fetch_count == 1
    factory.fail_fetch = False
    clock.now += 31
    assert (await verifier.verify(factory.token("u-4"))).subject == "u-4"


async def test_unusable_jwks_entries_are_skipped() -> None:
    async def bad() -> dict[str, object]:
        return {"keys": [{"kid": "ec-1", "kty": "EC", "crv": "nope"}]}

    verifier = TokenVerifier(make_settings(supabase_url="https://test.supabase.co"), fetcher=bad)
    with pytest.raises(InvalidTokenError):
        await verifier.verify(JwtFactory().token())
