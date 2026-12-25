"""The real HTTP JWKS fetcher, against a throwaway local HTTP server."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import ClassVar

import httpx
import pytest

from app.core.security import TokenVerifier, http_jwks_fetcher
from tests.conftest import make_settings
from tests.jwt_factory import JwtFactory


class _Handler(BaseHTTPRequestHandler):
    jwks: ClassVar[dict[str, object]] = {}
    mode: ClassVar[str] = "ok"
    hits: ClassVar[int] = 0

    def do_GET(self) -> None:
        type(self).hits += 1
        if self.path != "/auth/v1/.well-known/jwks.json":
            self.send_response(404)
            self.end_headers()
            return
        if type(self).mode == "500":
            self.send_response(500)
            self.end_headers()
            return
        body = b"not json" if type(self).mode == "garbage" else json.dumps(type(self).jwks).encode()
        if type(self).mode == "wrong-shape":
            body = b'{"keys": "nope"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:  # keep test output quiet
        pass


@pytest.fixture
def jwks_server() -> Iterator[tuple[str, JwtFactory]]:
    factory = JwtFactory()
    _Handler.jwks = factory.jwks()
    _Handler.mode = "ok"
    _Handler.hits = 0
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", factory
    server.shutdown()
    thread.join(timeout=2)


async def test_fetches_and_parses_the_document(jwks_server: tuple[str, JwtFactory]) -> None:
    base, factory = jwks_server
    fetch = http_jwks_fetcher(f"{base}/auth/v1/.well-known/jwks.json", 2.0)
    document = await fetch()
    assert {k["kid"] for k in document["keys"]} == set(factory.keys)


@pytest.mark.parametrize("mode", ["500", "garbage", "wrong-shape"])
async def test_bad_responses_raise(jwks_server: tuple[str, JwtFactory], mode: str) -> None:
    base, _ = jwks_server
    _Handler.mode = mode
    fetch = http_jwks_fetcher(f"{base}/auth/v1/.well-known/jwks.json", 2.0)
    with pytest.raises((httpx.HTTPError, ValueError)):
        await fetch()


async def test_verifier_end_to_end_over_http_with_derived_urls(
    jwks_server: tuple[str, JwtFactory],
) -> None:
    base, factory = jwks_server
    settings = make_settings(supabase_url=base)  # issuer and JWKS URL derive from this
    verifier = TokenVerifier(settings)
    token = factory.token("http-user", issuer=f"{base}/auth/v1")
    assert (await verifier.verify(token)).subject == "http-user"
    await verifier.verify(token)
    assert _Handler.hits == 1  # second verification is served from cache
