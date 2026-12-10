"""Sign-in: server-side Google OIDC (authorization code) + signed session cookie + the GCS-held allowlist.

Translated from the ETA/e-IRIS design. Lessons kept: hd=even.in only for staff; the redirect URI is a constant (never the request host);
random state in a Lax cookie that covers the callback, compared exactly and cleared first; the callback answers 200 HTML that sets the
session cookie (a 302 would be fine for Lax, but this matches ETA and survives a Strict change); own cookie, own secret, own audience;
secrets only from env (Secret Manager on Cloud Run). Fail closed everywhere. No PyJWT: HS256 via hmac, RS256 via cryptography."""
import base64, datetime as dt, hashlib, hmac, html, json, logging, os, re, secrets, time
from fastapi import HTTPException, Request

log = logging.getLogger("mrd.auth")
ROLES = ("scanner", "reviewer", "admin")
ALLOWLIST_KEY = "config/allowlist.json"

EVEN_DOMAIN = "even.in"
SESSION_COOKIE = "mrd_session"
STATE_COOKIE = "mrd_oauth_state"
STATE_PATH = "/auth/google"          # covers /auth/google/callback
SESSION_AUDIENCE = "mrd-upload"
SESSION_TTL = 8 * 3600
SKEW = 60                            # seconds of clock skew tolerated on iat / Google's exp
MIN_JWT_SECRET = 32                  # bytes
STATE_TTL = 600
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_CERTS = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
DEFAULT_REDIRECT_URI = "https://mrd-upload-55cvpmu4jq-el.a.run.app/auth/google/callback"


# ---- small JWT helpers (no PyJWT) -------------------------------------------------------------------------------------------------
def _b64e(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _b64d(s):
    """Strict base64url (no padding, no stray characters, canonical): a signature with junk appended must not decode to the same bytes."""
    if not isinstance(s, str) or not re.fullmatch(r"[A-Za-z0-9_-]*", s):
        raise ValueError("base64url")
    out = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    if _b64e(out) != s:
        raise ValueError("base64url not canonical")
    return out


def _json_part(s):
    return json.loads(_b64d(s))


def sign_hs256(claims, secret):
    if len((secret or "").encode()) < MIN_JWT_SECRET:
        raise ValueError("JWT secret missing or shorter than 32 bytes")
    head = _b64e(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64e(json.dumps(claims, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64e(sig)}"


def verify_hs256(token, secret, audience, now):
    """Claims dict, or None for anything wrong (bad signature, wrong alg/audience, expired, no secret)."""
    if len((secret or "").encode()) < MIN_JWT_SECRET or not token or token.count(".") != 2:
        return None
    try:
        head_s, body_s, sig_s = token.split(".")
        if _json_part(head_s).get("alg") != "HS256":
            return None
        want = hmac.new(secret.encode(), f"{head_s}.{body_s}".encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(want, _b64d(sig_s)):
            return None
        c = _json_part(body_s)
        if c.get("aud") != audience or not isinstance(c.get("exp"), (int, float)) or c["exp"] <= now:
            return None
        if not isinstance(c.get("iat"), (int, float)) or c["iat"] > now + SKEW:
            return None
        return c
    except Exception:
        return None


def verify_google_id_token(token, jwks, client_id, now):
    """Verify RS256 signature against the JWKS ({kid: jwk}), issuer, audience, exp. Returns the claims or raises ValueError."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    if not client_id or token.count(".") != 2:
        raise ValueError("malformed")
    head_s, body_s, sig_s = token.split(".")
    head = _json_part(head_s)
    if head.get("alg") != "RS256":
        raise ValueError("alg")
    jwk = jwks.get(head.get("kid"))
    if not jwk or jwk.get("kty") != "RSA":
        raise ValueError("kid")
    pub = rsa.RSAPublicNumbers(int.from_bytes(_b64d(jwk["e"]), "big"), int.from_bytes(_b64d(jwk["n"]), "big")).public_key()
    try:
        pub.verify(_b64d(sig_s), f"{head_s}.{body_s}".encode(), padding.PKCS1v15(), hashes.SHA256())
    except Exception:
        raise ValueError("signature")
    c = _json_part(body_s)
    if c.get("iss") not in ISSUERS:
        raise ValueError("issuer")
    aud = c.get("aud")
    if not (aud == client_id or (isinstance(aud, list) and client_id in aud)):
        raise ValueError("audience")
    if not isinstance(c.get("exp"), (int, float)) or c["exp"] + SKEW <= now:
        raise ValueError("expired")
    if not isinstance(c.get("iat"), (int, float)) or c["iat"] > now + SKEW:
        raise ValueError("iat")
    if not c.get("sub"):
        raise ValueError("sub")
    return c


# ---- Google client (all network behind two injectable callables) --------------------------------------------------------------------
def _default_fetch_jwks():
    import requests
    r = requests.get(GOOGLE_CERTS, timeout=10)
    r.raise_for_status()
    return {k["kid"]: k for k in r.json()["keys"]}


def _email(v):
    v = str(v or "").strip()
    return v.lower() if v.isascii() else v      # non-ASCII stays as-is so decide() can refuse it


class GoogleOAuth:
    def __init__(self, client_id="", client_secret="", jwt_secret="", redirect_uri="", exchange=None, fetch_jwks=None, clock=time.time):
        self.client_id, self.client_secret, self.jwt_secret = (client_id or "").strip(), (client_secret or "").strip(), (jwt_secret or "").strip()
        self.redirect_uri = (redirect_uri or "").strip() or DEFAULT_REDIRECT_URI
        self._exchange, self._fetch, self.clock = exchange or self._http_exchange, fetch_jwks or _default_fetch_jwks, clock
        self._keys, self._keys_at = {}, -1e18

    @classmethod
    def from_env(cls, **kw):
        e = os.environ.get
        return cls(e("GOOGLE_OAUTH_CLIENT_ID", ""), e("GOOGLE_OAUTH_CLIENT_SECRET", ""), e("MRD_JWT_SECRET", ""), e("GOOGLE_OAUTH_REDIRECT_URI", ""), **kw)

    def configured(self):
        return bool(self.client_id and self.client_secret and len(self.jwt_secret.encode()) >= MIN_JWT_SECRET)

    def auth_url(self, state, staff):
        from urllib.parse import urlencode
        p = {"client_id": self.client_id, "redirect_uri": self.redirect_uri, "response_type": "code", "scope": "openid email profile",
             "state": state, "prompt": "select_account", "access_type": "online"}
        if staff:
            p["hd"] = EVEN_DOMAIN
        return f"{GOOGLE_AUTH}?{urlencode(p)}"

    def _http_exchange(self, code):
        import requests
        r = requests.post(GOOGLE_TOKEN, data={"code": code, "client_id": self.client_id, "client_secret": self.client_secret,
                                              "redirect_uri": self.redirect_uri, "grant_type": "authorization_code"}, timeout=10)
        r.raise_for_status()
        return r.json()["id_token"]

    def _jwks(self, force=False):
        if force or not self._keys or self.clock() - self._keys_at > 3600:
            self._keys, self._keys_at = self._fetch(), self.clock()
        return self._keys

    def identity(self, code):
        """Code -> verified Google identity {email, email_verified, hd}. Raises on any failure."""
        tok = self._exchange(code)
        try:
            c = verify_google_id_token(tok, self._jwks(), self.client_id, self.clock())
        except ValueError as e:
            if str(e) != "kid":
                raise
            c = verify_google_id_token(tok, self._jwks(force=True), self.client_id, self.clock())   # key rotation
        return {"email": _email(c.get("email")), "email_verified": c.get("email_verified") is True,
                "hd": c.get("hd") if isinstance(c.get("hd"), str) else None}

    def sign_session(self, email, hd):
        now = int(self.clock())
        claims = {"email": email, "aud": SESSION_AUDIENCE, "iat": now, "exp": now + SESSION_TTL}
        if hd:
            claims["hd"] = hd
        return sign_hs256(claims, self.jwt_secret)

    def read_session(self, token):
        return verify_hs256(token, self.jwt_secret, SESSION_AUDIENCE, self.clock())


# ---- allowlist + the decision ----------------------------------------------------------------------------------------------------
class Allowlist:
    def __init__(self, store, ttl=60, clock=time.time):
        self.store, self.ttl, self.clock = store, ttl, clock
        self._at, self._users = -1e18, {}

    def users(self):
        if self.clock() - self._at > self.ttl:
            doc = self.store.get_json(ALLOWLIST_KEY, {"users": []}) or {"users": []}
            self._users = {u["email"].strip().lower(): u for u in doc.get("users", []) if u.get("role") in ROLES}
            self._at = self.clock()
        return self._users

    def lookup(self, email):
        return self.users().get((email or "").strip().lower())


def _valid_after(v):
    """Epoch seconds of an entry's sessions_valid_after (ISO 8601; naive = UTC). Anything unparseable raises: fail closed."""
    d = dt.datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).timestamp()


def decide(email, email_verified, hd, entry, iat=None):
    """None if allowed, else a reason code. Used at sign-in (with the live Google claims) and on every request (with the session's hd and iat)."""
    email = (email or "").strip()
    if not email or not email_verified:
        return "unverified_email"
    if not email.isascii():                     # checked BEFORE lowercasing: U+212A (Kelvin sign) lowercases to "k"; never accept look-alikes
        return "bad_email"
    email = email.lower()
    if entry is None:
        return "not_listed"
    if entry.get("active", True) is not True:   # "false", 0, null all mean off
        return "inactive"
    if iat is not None and entry.get("sessions_valid_after") not in (None, ""):
        try:
            if iat < _valid_after(entry["sessions_valid_after"]):
                return "revoked"
        except Exception:
            return "revoked"
    if email.endswith("@" + EVEN_DOMAIN):
        if hd != EVEN_DOMAIN:
            return "not_workspace"
    elif entry.get("external") is not True:
        return "not_external"
    return None


REFUSALS = {
    "not_listed": "This Google account is not on the approved list. Please ask the Even records team to add it.",
    "inactive": "This Google account is not on the approved list. Please ask the Even records team to add it.",
    "not_workspace": "This Google account is not on the approved list. Please ask the Even records team to add it.",
    "not_external": "This Google account is not on the approved list. Please ask the Even records team to add it.",
    "bad_email": "This Google account is not on the approved list. Please ask the Even records team to add it.",
    "revoked": "You were signed out. Please sign in again.",
    "unverified_email": "Google did not confirm this email address. Try another account.",
    "config": "Sign-in is not switched on yet.",
    "state": "That sign-in attempt expired. Please try again.",
    "denied": "Sign-in was cancelled.",
    "verify": "Sign-in failed. Please try again.",
}


def landing(to):
    """200 HTML that navigates to `to` (a server-side constant) from this origin; the caller attaches cookies to the response."""
    a = html.escape(to, quote=True)
    return ('<!doctype html><html><head><meta charset="utf-8"><meta name="robots" content="noindex">'
            f'<meta http-equiv="refresh" content="0;url={a}"><title>Signing in</title></head><body>'
            f'<script>location.replace({json.dumps(to)});</script><noscript><a href="{a}">Continue</a></noscript></body></html>')


def new_state():
    return secrets.token_hex(16)


class Auth:
    def __init__(self, allowlist, oauth, dev_trust=False):
        self.allowlist, self.oauth, self.dev_trust = allowlist, oauth, dev_trust

    def user(self, request: Request):
        if self.dev_trust and request.headers.get("x-dev-email"):
            email, hd, verified = request.headers["x-dev-email"], None, True
            entry = self.allowlist.lookup(email)
            if entry is None or entry.get("active", True) is not True:
                raise HTTPException(403, REFUSALS["not_listed"])      # dev path skips the domain rule only
        else:
            c = self.oauth.read_session(request.cookies.get(SESSION_COOKIE, ""))
            if not c or not c.get("email"):
                raise HTTPException(401, "Please sign in with your Google account.")
            email, hd, verified = c["email"], c.get("hd"), True
            entry = self.allowlist.lookup(email)
            # Re-applied on every request: removing/deactivating an entry, or dropping its external flag, ends the session.
            why = decide(email, verified, hd, entry, iat=c.get("iat"))
            if why:
                raise HTTPException(401, REFUSALS.get(why, REFUSALS["not_listed"]),
                                    headers={"Set-Cookie": f"{SESSION_COOKIE}=; Max-Age=0; Path=/; HttpOnly; Secure; SameSite=Lax"})
        return {"email": email.lower(), "role": entry["role"], "site": entry.get("site", "EHRC")}
