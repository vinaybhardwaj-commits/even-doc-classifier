"""A stand-in for Google for tests and local_dev ONLY: an RSA key, a JWKS, and a token endpoint keyed by fake codes. Never imported by the service."""
import base64, json, time
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from . import auth as A

CLIENT_ID = "test-client.apps.example"


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class FakeGoogle:
    def __init__(self, client_id=CLIENT_ID, kid="k1"):
        self.client_id, self.kid = client_id, kid
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.codes = {}

    def jwks(self):
        n = self.key.public_key().public_numbers()
        enc = lambda i: _b64(i.to_bytes((i.bit_length() + 7) // 8, "big"))
        return {self.kid: {"kty": "RSA", "kid": self.kid, "alg": "RS256", "use": "sig", "n": enc(n.n), "e": enc(n.e)}}

    def token(self, email, hd=None, verified=True, aud=None, iss="https://accounts.google.com", exp_in=3600, alg="RS256", key=None):
        now = int(time.time())
        claims = {"iss": iss, "aud": aud or self.client_id, "sub": "1234", "email": email, "email_verified": verified, "iat": now, "exp": now + exp_in}
        if hd:
            claims["hd"] = hd
        head = _b64(json.dumps({"alg": alg, "kid": self.kid, "typ": "JWT"}).encode())
        body = _b64(json.dumps(claims).encode())
        sig = (key or self.key).sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{head}.{body}.{_b64(sig)}"

    def code_for(self, **kw):
        code = f"code-{len(self.codes)}"
        self.codes[code] = self.token(**kw)
        return code

    def exchange(self, code):
        return self.codes.pop(code)          # a code works once; unknown code -> KeyError -> sign-in refused

    def oauth(self, client_secret="test-secret", jwt_secret="test-jwt-secret-0123456789-abcdefghijklmnop", **kw):
        return A.GoogleOAuth(self.client_id, client_secret, jwt_secret, exchange=self.exchange, fetch_jwks=self.jwks, **kw)
