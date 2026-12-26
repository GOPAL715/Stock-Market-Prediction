"""External OAuth/OIDC login provider support (issue #156).

Standard Authorization Code + OIDC ID-token flow with state, nonce and PKCE
validation. Provider discovery and JWKS/token calls use an injectable
transport so tests run fully offline. PyJWT is used for signature and claim
verification; no provider-specific SDK is required.
"""

import base64
import hashlib
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import jwt
from jwt.algorithms import RSAAlgorithm

ALLOWED_ALGS = ("RS256", "ES256", "PS256")
DEFAULT_SCOPES = "openid email profile"
STATE_TTL_S = 600
JWKS_CACHE_S = 300

# (url, method, data, headers) -> decoded JSON body. Transport raises on
# network/HTTP errors; failures are surfaced as provider errors, never logged
# with credentials.
Transport = Callable[[str, str, dict[str, Any] | None, dict[str, Any] | None], dict[str, Any]]


class OIDCError(RuntimeError):
    """Configuration, transport, or token-verification failure."""


@dataclass(frozen=True)
class OIDCProviderConfig:
    name: str
    issuer: str
    client_id: str
    client_secret: str
    redirect_uri: str
    discovery_url: str = ""
    scopes: str = DEFAULT_SCOPES
    timeout_s: float = 8.0
    auto_register: bool = True


def default_transport(url: str, method: str, data: Any = None,
                      headers: dict[str, str] | None = None) -> dict[str, Any]:
    """HTTP JSON transport using requests (the project's existing dependency)."""
    import requests

    resp = requests.request(method.upper(), url, data=data, headers=headers,
                            timeout=8.0)
    resp.raise_for_status()
    return resp.json()


def providers_from_env(env: dict[str, str] | None = None,
                       base_url: str = "") -> dict[str, OIDCProviderConfig]:
    """Build provider configs from ``STOCK_OIDC_*`` environment variables.

    ``STOCK_OIDC_PROVIDERS=google,github`` selects provider names; for each
    ``NAME`` set ``STOCK_OIDC_<NAME>_ISSUER``, ``CLIENT_ID``, ``CLIENT_SECRET``
    and optionally ``REDIRECT_URI``, ``DISCOVERY_URL``, ``SCOPES``.
    """
    env = dict(env or {})
    names = [n.strip().lower() for n in env.get("STOCK_OIDC_PROVIDERS", "").split(",")
             if n.strip()]
    auto_register = env.get("STOCK_OAUTH_AUTO_REGISTER", "1").strip().lower() not in {
        "0", "false", "no"}
    base = str(base_url or "").rstrip("/")
    out: dict[str, OIDCProviderConfig] = {}
    for name in names:
        prefix = "STOCK_OIDC_" + name.upper().replace("-", "_") + "_"
        issuer = env.get(prefix + "ISSUER", "").strip()
        client_id = env.get(prefix + "CLIENT_ID", "").strip()
        client_secret = env.get(prefix + "CLIENT_SECRET", "").strip()
        if not (issuer and client_id and client_secret):
            continue
        redirect = env.get(prefix + "REDIRECT_URI", "").strip() \
            or f"{base}/oauth/{name}/callback"
        out[name] = OIDCProviderConfig(
            name=name, issuer=issuer, client_id=client_id,
            client_secret=client_secret, redirect_uri=redirect,
            discovery_url=env.get(prefix + "DISCOVERY_URL", "").strip(),
            scopes=env.get(prefix + "SCOPES", "").strip() or DEFAULT_SCOPES,
            auto_register=auto_register,
        )
    return out


def generate_pkce() -> tuple[str, str]:
    """Return ``(verifier, S256_challenge)`` for PKCE."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


class OIDCClient:
    """Single OIDC provider client with discovery, PKCE and ID-token checks."""

    def __init__(self, config: OIDCProviderConfig, transport: Transport | None = None,
                 now: Callable[[], float] | None = None) -> None:
        self.config = config
        self.transport: Transport = transport or default_transport
        self._now = now or time.time
        self._discovery: dict[str, Any] | None = None
        self._jwks_cache: tuple[float, dict[str, Any]] | None = None

    def discover(self, force: bool = False) -> dict[str, Any]:
        if self._discovery is not None and not force:
            return self._discovery
        url = self.config.discovery_url or (
            self.config.issuer.rstrip("/") + "/.well-known/openid-configuration")
        doc = self.transport(url, "GET", None, {"Accept": "application/json"})
        if not isinstance(doc, dict):
            raise OIDCError("Invalid discovery document")
        if doc.get("issuer") != self.config.issuer:
            raise OIDCError("Discovery issuer mismatch")
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not doc.get(key):
                raise OIDCError(f"Discovery missing {key}")
        self._discovery = doc
        return doc

    def authorization_url(self, state: str, nonce: str,
                          code_challenge: str | None = None) -> str:
        doc = self.discover()
        params = {
            "response_type": "code",
            "client_id": self.config.client_id,
            "redirect_uri": self.config.redirect_uri,
            "scope": self.config.scopes,
            "state": state,
            "nonce": nonce,
        }
        if code_challenge:
            params["code_challenge"] = code_challenge
            params["code_challenge_method"] = "S256"
        sep = "&" if "?" in doc["authorization_endpoint"] else "?"
        return doc["authorization_endpoint"] + sep + urlencode(params)

    def exchange_code(self, code: str,
                      code_verifier: str | None = None) -> dict[str, Any]:
        doc = self.discover()
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.config.redirect_uri,
            "client_id": self.config.client_id,
            "client_secret": self.config.client_secret,
        }
        if code_verifier:
            data["code_verifier"] = code_verifier
        tokens = self.transport(doc["token_endpoint"], "POST", data,
                                {"Accept": "application/json",
                                 "Content-Type": "application/x-www-form-urlencoded"})
        if not isinstance(tokens, dict) or not tokens.get("access_token"):
            raise OIDCError("Token endpoint did not return an access token")
        return tokens

    def _jwks(self, force: bool = False) -> dict[str, Any]:
        now = self._now()
        if self._jwks_cache and not force and now - self._jwks_cache[0] < JWKS_CACHE_S:
            return self._jwks_cache[1]
        doc = self.discover()
        jwks = self.transport(doc["jwks_uri"], "GET", None,
                              {"Accept": "application/json"})
        keys = (jwks or {}).get("keys")
        if not isinstance(keys, list):
            raise OIDCError("Invalid JWKS document")
        by_kid: dict[str, Any] = {}
        for jwk in keys:
            if not isinstance(jwk, dict) or not jwk.get("kid"):
                continue
            try:
                if jwk.get("kty") == "RSA":
                    by_kid[jwk["kid"]] = RSAAlgorithm.from_jwk(json.dumps(jwk))
                else:
                    by_kid[jwk["kid"]] = jwt.PyJWK.from_dict(jwk).key
            except (ValueError, TypeError, jwt.PyJWKError):
                continue
        self._jwks_cache = (now, by_kid)
        return by_kid

    def verify_id_token(self, id_token: str, nonce: str,
                        leeway_s: float = 30) -> dict[str, Any]:
        """Verify signature, issuer, audience, expiry and nonce; return claims."""
        if not id_token or not nonce:
            raise OIDCError("Missing ID token or nonce")
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as exc:
            raise OIDCError("Malformed ID token") from exc
        alg = header.get("alg")
        if alg not in ALLOWED_ALGS:
            raise OIDCError("Unsupported ID token algorithm")
        kid = header.get("kid")
        keys = self._jwks(force=(kid is None))
        key = keys.get(kid) if kid else next(iter(keys.values()), None)
        if key is None:
            # One forced JWKS refresh handles key rotation.
            keys = self._jwks(force=True)
            key = keys.get(kid) if kid else next(iter(keys.values()), None)
        if key is None:
            raise OIDCError("No matching signing key")
        try:
            claims = jwt.decode(
                id_token, key, algorithms=[alg],
                audience=self.config.client_id, issuer=self.config.issuer,
                leeway=leeway_s, options={"require": ["exp", "iat", "sub", "iss", "aud"]})
        except jwt.PyJWTError as exc:
            raise OIDCError("Invalid ID token") from exc
        if not secrets.compare_digest(str(claims.get("nonce") or ""), str(nonce)):
            raise OIDCError("Nonce mismatch")
        return claims

    def userinfo(self, access_token: str) -> dict[str, Any]:
        """Best-effort userinfo lookup for profile fields missing in the ID token."""
        doc = self.discover()
        endpoint = doc.get("userinfo_endpoint")
        if not endpoint:
            return {}
        try:
            data = self.transport(endpoint, "GET", None,
                                  {"Authorization": f"Bearer {access_token}",
                                   "Accept": "application/json"})
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

