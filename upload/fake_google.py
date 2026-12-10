"""A stand-in for Google for tests and local_dev ONLY: an RSA key, a JWKS, and a signer of GIS-style ID tokens. Never imported by the service."""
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

    def jwks(self):
        n = self.key.public_key().public_numbers()
        enc = lambda i: _b64(i.to_bytes((i.bit_length() + 7) // 8, "big"))
        return {self.kid: {"kty": "RSA", "kid": self.kid, "alg": "RS256", "use": "sig", "n": enc(n.n), "e": enc(n.e)}}

    def token(self, email, hd=None, verified=True, aud=None, iss="https://accounts.google.com", exp_in=3600, alg="RS256", key=None, nonce=None, kid=None, azp=None):
        now = int(time.time())
        claims = {"iss": iss, "aud": aud or self.client_id, "sub": "1234", "email": email, "email_verified": verified, "iat": now, "exp": now + exp_in}
        if hd:
            claims["hd"] = hd
        if azp is not None:
            claims["azp"] = azp
        if nonce is not None:
            claims["nonce"] = nonce
        head = _b64(json.dumps({"alg": alg, "kid": kid or self.kid, "typ": "JWT"}).encode())
        body = _b64(json.dumps(claims).encode())
        sig = (key or self.key).sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{head}.{body}.{_b64(sig)}"

    def oauth(self, jwt_secret="test-jwt-secret-0123456789-abcdefghijklmnop", **kw):
        return A.GoogleOAuth(self.client_id, jwt_secret, fetch_jwks=self.jwks, **kw)
