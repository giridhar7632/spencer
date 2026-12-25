"""Signs Supabase-shaped JWTs with local key pairs and serves the matching JWKS."""

import json
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

ISSUER = "https://test.supabase.co/auth/v1"
AUDIENCE = "authenticated"


class SigningKey:
    def __init__(self, kid: str, algorithm: str) -> None:
        self.kid = kid
        self.algorithm = algorithm
        if algorithm == "ES256":
            self.private: Any = ec.generate_private_key(ec.SECP256R1())
            self._jwk = json.loads(ECAlgorithm.to_jwk(self.private.public_key()))
        elif algorithm == "RS256":
            self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            self._jwk = json.loads(RSAAlgorithm.to_jwk(self.private.public_key()))
        else:
            raise ValueError(algorithm)
        self._jwk.update({"kid": kid, "use": "sig", "alg": algorithm})

    @property
    def jwk(self) -> dict[str, Any]:
        return dict(self._jwk)


class JwtFactory:
    """One instance = one fake Supabase project. `fetcher` plugs into TokenVerifier."""

    def __init__(self) -> None:
        self.keys: dict[str, SigningKey] = {
            "ec-1": SigningKey("ec-1", "ES256"),
            "rsa-1": SigningKey("rsa-1", "RS256"),
        }
        self._baseline = dict(self.keys)
        self.fetch_count = 0
        self.fail_fetch = False

    def reset(self) -> None:
        self.keys = dict(self._baseline)
        self.fetch_count = 0
        self.fail_fetch = False

    def jwks(self) -> dict[str, Any]:
        return {"keys": [k.jwk for k in self.keys.values()]}

    async def fetcher(self) -> dict[str, Any]:
        self.fetch_count += 1
        if self.fail_fetch:
            raise ConnectionError("jwks endpoint down")
        return self.jwks()

    def rotate(self, *, keep_old: bool = False) -> SigningKey:
        """Publish a new ES256 key (as when an operator rotates signing keys in Supabase)."""
        new = SigningKey(f"ec-{len(self.keys) + 1}", "ES256")
        if not keep_old:
            self.keys = {}
        self.keys[new.kid] = new
        return new

    def token(
        self,
        sub: str = "user-a",
        *,
        email: str | None = "a@example.com",
        kid: str = "ec-1",
        key: SigningKey | None = None,
        audience: str | None = AUDIENCE,
        issuer: str | None = ISSUER,
        expires_in: float = 3600,
        extra: dict[str, Any] | None = None,
        drop: tuple[str, ...] = (),
        header_alg: str | None = None,
    ) -> str:
        signing = key or self.keys[kid]
        now = int(time.time())
        claims: dict[str, Any] = {
            "sub": sub,
            "iat": now,
            "exp": now + int(expires_in),
            "aud": audience,
            "iss": issuer,
            "role": "authenticated",
        }
        if email is not None:
            claims["email"] = email
        claims.update(extra or {})
        for name in drop:
            claims.pop(name, None)
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(
            claims,
            signing.private,
            algorithm=header_alg or signing.algorithm,
            headers={"kid": signing.kid},
        )
