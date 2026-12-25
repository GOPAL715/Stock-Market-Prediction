"""Offline OIDC / OAuth login and account-linking contract tests."""

import tempfile
import time
import unittest
from urllib.parse import parse_qs, urlparse

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from app import create_app
from market import MarketEngine
from oidc import OIDCClient, OIDCError, OIDCProviderConfig, generate_pkce, providers_from_env


def _rsa_jwk():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub = key.public_key().public_numbers()
    jwk = {
        "kty": "RSA", "kid": "test-key", "alg": "RS256", "use": "sig",
        "n": jwt.utils.base64url_encode(pub.n.to_bytes((pub.n.bit_length() + 7) // 8, "big")).decode(),
        "e": jwt.utils.base64url_encode(pub.e.to_bytes((pub.e.bit_length() + 7) // 8, "big")).decode(),
    }
    return key, jwk


class StubProvider:
    """In-memory OIDC discovery/token/JWKS/userinfo transport."""

    def __init__(self, key, jwk, issuer="https://id.test", client_id="stock-app"):
        self.key = key
        self.jwk = jwk
        self.issuer = issuer
        self.client_id = client_id
        self.tokens = {}
        self.last_token_post = None

    def __call__(self, url, method, data=None, headers=None):
        if url.endswith("/.well-known/openid-configuration"):
            return {
                "issuer": self.issuer,
                "authorization_endpoint": self.issuer + "/authorize",
                "token_endpoint": self.issuer + "/token",
                "jwks_uri": self.issuer + "/jwks",
                "userinfo_endpoint": self.issuer + "/userinfo",
            }
        if url.endswith("/jwks"):
            return {"keys": [self.jwk]}
        if url.endswith("/token"):
            self.last_token_post = data
            return self.tokens
        if url.endswith("/userinfo"):
            return {"email": "friend@example.com"}
        raise AssertionError(f"Unexpected transport URL: {url}")


def _temp_path():
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    return f.name


class OIDCUnitTests(unittest.TestCase):
    def setUp(self):
        self.key, self.jwk = _rsa_jwk()
        self.cfg = OIDCProviderConfig(
            name="demo", issuer="https://id.test", client_id="stock-app",
            client_secret="s3cret", redirect_uri="http://localhost:5000/oauth/demo/callback")
        self.stub = StubProvider(self.key, self.jwk)
        self.client = OIDCClient(self.cfg, transport=self.stub, now=lambda: 1_700_000_000)

    def test_env_config_and_pkce(self):
        cfg = providers_from_env({
            "STOCK_OIDC_PROVIDERS": "demo, incomplete",
            "STOCK_OIDC_DEMO_ISSUER": "https://id.test",
            "STOCK_OIDC_DEMO_CLIENT_ID": "cid",
            "STOCK_OIDC_DEMO_CLIENT_SECRET": "secret",
        }, "http://localhost:5000")
        self.assertEqual(set(cfg), {"demo"})
        self.assertEqual(cfg["demo"].redirect_uri,
                         "http://localhost:5000/oauth/demo/callback")
        verifier, challenge = generate_pkce()
        self.assertNotEqual(verifier, challenge)
        self.assertEqual(len(challenge), 43)

    def test_authorization_url_and_token_exchange(self):
        url = self.client.authorization_url("st", "no", code_challenge="ch")
        q = parse_qs(urlparse(url).query)
        self.assertEqual(q["state"], ["st"])
        self.assertEqual(q["nonce"], ["no"])
        self.assertEqual(q["code_challenge"], ["ch"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.stub.tokens = {"access_token": "at", "id_token": "ignored"}
        tokens = self.client.exchange_code("code123", code_verifier="ver")
        self.assertEqual(tokens["access_token"], "at")
        self.assertEqual(self.stub.last_token_post["code"], "code123")
        self.assertEqual(self.stub.last_token_post["code_verifier"], "ver")

    def test_id_token_verification_and_rejections(self):
        now = int(time.time())
        claims = {"iss": self.cfg.issuer, "aud": self.cfg.client_id,
                  "sub": "friend-1", "nonce": "n1", "iat": now, "exp": now + 300}
        good = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "test-key"})
        self.assertEqual(self.client.verify_id_token(good, "n1")["sub"], "friend-1")
        with self.assertRaises(OIDCError):
            self.client.verify_id_token(good, "wrong-nonce")
        bad_aud = jwt.encode({**claims, "aud": "other"}, self.key,
                             algorithm="RS256", headers={"kid": "test-key"})
        with self.assertRaises(OIDCError):
            self.client.verify_id_token(bad_aud, "n1")
        expired = jwt.encode({**claims, "exp": now - 100}, self.key,
                             algorithm="RS256", headers={"kid": "test-key"})
        with self.assertRaises(OIDCError):
            self.client.verify_id_token(expired, "n1")
        # alg=none is rejected before key lookup.
        none_tok = jwt.encode(claims, key="", algorithm="none")
        with self.assertRaises(OIDCError):
            self.client.verify_id_token(none_tok, "n1")

    def test_discovery_issuer_mismatch(self):
        cfg = OIDCProviderConfig(name="bad", issuer="https://other.test",
                                 client_id="c", client_secret="s",
                                 redirect_uri="http://localhost/callback")
        client = OIDCClient(cfg, transport=self.stub)
        with self.assertRaises(OIDCError):
            client.discover()


class OAuthCallbackTests(unittest.TestCase):
    def setUp(self):
        self.key, self.jwk = _rsa_jwk()
        self.cfg = OIDCProviderConfig(
            name="demo", issuer="https://id.test", client_id="stock-app",
            client_secret="s3cret", redirect_uri="http://localhost/oauth/demo/callback")
        self.stub = StubProvider(self.key, self.jwk)
        self.app = create_app(db_path=_temp_path(), market=MarketEngine(mode="simulated"),
                              start_live=False, auth_required=False)
        self.app.config["OIDC_PROVIDERS"] = {"demo": self.cfg}
        self.app.config["OIDC_TRANSPORT"] = self.stub
        # Rebuild clients with the injected transport (create_app read config
        # before this test set it, so register the configured client directly).
        self.app.config["OIDC_CLIENTS"]["demo"] = OIDCClient(self.cfg, transport=self.stub)
        self.client = self.app.test_client()
        self.store = self.app.config["STORE"]

    def _id_token(self, sub="friend-1", nonce="n", email="friend@example.com"):
        now = int(time.time())
        return jwt.encode({
            "iss": self.cfg.issuer, "aud": self.cfg.client_id, "sub": sub,
            "email": email, "nonce": nonce, "iat": now, "exp": now + 300,
        }, self.key, algorithm="RS256", headers={"kid": "test-key"})

    def test_login_and_callback_creates_linked_account(self):
        self.assertEqual(self.client.get("/api/oauth/providers").get_json()["providers"][0]["name"],
                         "demo")
        resp = self.client.get("/oauth/demo/login?next=/portfolio")
        self.assertEqual(resp.status_code, 302)
        q = parse_qs(urlparse(resp.headers["Location"]).query)
        state, nonce = q["state"][0], q["nonce"][0]
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.stub.tokens = {"access_token": "at", "id_token": self._id_token(nonce=nonce)}
        cb = self.client.get(f"/oauth/demo/callback?code=abc&state={state}")
        self.assertEqual(cb.status_code, 302, cb.get_data(as_text=True)[:300])
        self.assertEqual(cb.headers["Location"], "/portfolio")
        with self.client.session_transaction() as sess:
            self.assertTrue(sess.get("user_id"))
            uid = sess["user_id"]
        self.assertEqual(self.store.oauth_account("demo", "friend-1")["user_id"], uid)
        self.assertEqual(len(self.store.oauth_accounts_for_user(uid)), 1)

    def test_state_nonce_and_signature_failures(self):
        self.client.get("/oauth/demo/login")
        bad = self.client.get("/oauth/demo/callback?code=abc&state=wrong")
        self.assertEqual(bad.status_code, 400)
        # Reuse a fresh state with a mismatched nonce.
        self.client.get("/oauth/demo/login")
        q = parse_qs(urlparse(self.client.get("/oauth/demo/login").headers["Location"]).query)
        state = q["state"][0]
        self.stub.tokens = {"access_token": "at", "id_token": self._id_token(nonce="other")}
        bad_nonce = self.client.get(f"/oauth/demo/callback?code=abc&state={state}")
        self.assertEqual(bad_nonce.status_code, 401)

    def test_linking_existing_account_and_unlink(self):
        uid = self.store.create_user("alice", "hash")
        with self.client.session_transaction() as sess:
            sess["user_id"] = uid
            sess["username"] = "alice"
        r = self.client.get("/oauth/demo/login")
        q = parse_qs(urlparse(r.headers["Location"]).query)
        state, nonce = q["state"][0], q["nonce"][0]
        self.stub.tokens = {"access_token": "at", "id_token": self._id_token(nonce=nonce)}
        self.assertEqual(self.client.get(
            f"/oauth/demo/callback?code=abc&state={state}").status_code, 302)
        self.assertEqual(self.store.oauth_account("demo", "friend-1")["user_id"], uid)
        self.assertEqual(self.client.get("/api/account/oauth-links").get_json()["links"][0]["provider"],
                         "demo")
        self.assertTrue(self.client.delete("/api/account/oauth-links/demo").get_json()["removed"])
        self.assertIsNone(self.store.oauth_account("demo", "friend-1"))


if __name__ == "__main__":
    unittest.main()
