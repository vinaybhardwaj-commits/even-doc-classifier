"""Sign-in: Google Identity Services ID tokens (no client secret) + signed session cookie + the GCS-held allowlist.

The page renders the "Sign in with Google" button; Google hands the page a signed ID token, the page POSTs it to /auth/google/idtoken and
the server verifies it with only the public client id (RS256 against Google's JWKS, iss, aud, exp/iat, and a per-page nonce bound to a
short-lived signed cookie). Kept from the ETA/e-IRIS design: hd=even.in only for staff; own cookie, own secret, own audience; secrets only
from env (Secret Manager on Cloud Run). Fail closed everywhere. No PyJWT: HS256 via hmac, RS256 via cryptography."""
import base64, datetime as dt, hashlib, hmac, json, logging, os, re, secrets, threading, time
from fastapi import HTTPException, Request
from mrdcommon.store import PreconditionFailed

log = logging.getLogger("mrd.auth")
ROLES = ("scanner", "reviewer", "admin")
ALLOWLIST_KEY = "config/allowlist.json"

EVEN_DOMAIN = "even.in"
SESSION_COOKIE = "mrd_session"
NONCE_COOKIE = "mrd_nonce"
NONCE_PATH = "/auth/google"          # covers /auth/google/idtoken
NONCE_TTL = 600
JWKS_MIN_REFRESH = 60               # seconds between forced (unknown-kid) JWKS refreshes
SESSION_AUDIENCE = "mrd-upload"
SESSION_TTL = 8 * 3600
SKEW = 60                            # seconds of clock skew tolerated on iat / Google's exp
MIN_JWT_SECRET = 32                  # bytes
GOOGLE_CERTS = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")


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
    if isinstance(aud, list):
        if client_id not in aud or c.get("azp") != client_id:       # a multi-audience token must have been issued TO us
            raise ValueError("audience")
    elif aud != client_id:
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
    def __init__(self, client_id="", jwt_secret="", fetch_jwks=None, clock=time.time, store=None):
        self.client_id, self.jwt_secret = (client_id or "").strip(), (jwt_secret or "").strip()
        self._fetch, self.clock = fetch_jwks or _default_fetch_jwks, clock
        self._keys, self._keys_at = {}, -1e18
        self.store = store                            # shared bucket: create-only used-nonce markers (set by create_app if not given)
        self._lock = threading.Lock()                 # single-flight JWKS fetch; also guards the used-nonce table
        self._used = {}                               # nonce -> expiry (single use, per instance; the cookie is cleared on use as well)

    @classmethod
    def from_env(cls, **kw):
        e = os.environ.get
        return cls(e("GOOGLE_OAUTH_CLIENT_ID", ""), e("MRD_JWT_SECRET", ""), **kw)

    def configured(self):
        return bool(self.client_id and len(self.jwt_secret.encode()) >= MIN_JWT_SECRET)

    def _jwks(self, force=False):
        """Cached JWKS. Fetches only when empty/older than 1 h, or on `force` if the last fetch was >= JWKS_MIN_REFRESH ago.
        One fetch at a time: concurrent callers wait, then reuse the result. Blocking: call from a worker thread, never the event loop."""
        with self._lock:
            age = self.clock() - self._keys_at
            if not self._keys or age > 3600 or (force and age >= JWKS_MIN_REFRESH):
                at, self._keys_at = self._keys_at, self.clock()      # stamp first: a failed fetch is throttled like a good one
                try:
                    self._keys = self._fetch()
                except Exception:
                    if not self._keys:
                        self._keys_at = at                          # nothing cached to serve: let the next request try again
                    raise
            return self._keys

    def _spend_nonce(self, nonce):
        """True the first time this nonce is presented to this instance (until its cookie would have expired anyway)."""
        with self._lock:
            now = self.clock()
            for k in [k for k, e in self._used.items() if e <= now]:
                del self._used[k]
            if nonce in self._used:
                return False
            self._used[nonce] = now + NONCE_TTL + SKEW
        if self.store is None:
            return True
        try:                                                   # create-only marker: exactly one instance wins
            self.store.put_json(USED_NONCE_PREFIX + hashlib.sha256(nonce.encode()).hexdigest() + ".json", {"at": int(now)}, if_generation=0)
            return True
        except PreconditionFailed:
            return False
        except Exception:
            log.warning("used-nonce marker write failed")      # fail closed
            return False

    # ---- per-page nonce: random value handed to GIS, bound to a signed HttpOnly cookie --------------------------------------------------
    def _nonce_sig(self, nonce, exp):
        return _b64e(hmac.new(self.jwt_secret.encode(), f"mrd-nonce|{nonce}|{exp}".encode(), hashlib.sha256).digest())

    def new_nonce(self):
        """(nonce for GIS, cookie value). Cookie = nonce.exp.sig (HMAC with MRD_JWT_SECRET)."""
        if not self.configured():
            raise ValueError("not configured")
        nonce, exp = secrets.token_hex(32), int(self.clock()) + NONCE_TTL
        return nonce, f"{nonce}.{exp}.{self._nonce_sig(nonce, exp)}"

    def read_nonce(self, cookie):
        """The nonce in a valid, unexpired nonce cookie, else None."""
        try:
            nonce, exp, sig = (cookie or "").split(".")
            if not re.fullmatch(r"[0-9a-f]{64}", nonce) or not exp.isdigit() or int(exp) <= self.clock():
                return None
            return nonce if self.configured() and hmac.compare_digest(self._nonce_sig(nonce, exp), sig) else None
        except Exception:
            return None

    def identity(self, token, nonce_cookie):
        """GIS ID token -> verified Google identity {email, email_verified, hd}. Raises ValueError on any failure."""
        if not self.configured():
            raise ValueError("config")
        want = self.read_nonce(nonce_cookie)
        if not want:
            raise ValueError("nonce cookie")
        try:
            c = verify_google_id_token(token, self._jwks(), self.client_id, self.clock())
        except ValueError as e:
            if str(e) != "kid":
                raise
            c = verify_google_id_token(token, self._jwks(force=True), self.client_id, self.clock())   # key rotation
        got = c.get("nonce")
        if not isinstance(got, str) or not hmac.compare_digest(got.encode(), want.encode()):
            raise ValueError("nonce")
        if not self._spend_nonce(want):
            raise ValueError("nonce replay")
        return {"email": _email(c.get("email")), "email_verified": c.get("email_verified") is True,
                "hd": c.get("hd") if isinstance(c.get("hd"), str) else None}

    def sign_session(self, email, hd):
        now = int(self.clock())
        claims = {"email": email, "aud": SESSION_AUDIENCE, "iat": now, "exp": now + SESSION_TTL, "jti": secrets.token_hex(16)}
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
    "verify": "Sign-in failed. Please try again.",
}


REVOKED_PREFIX = "state/revoked-sessions/"
USED_NONCE_PREFIX = "state/used-nonces/"


class Revocations:
    """Server-side logout: a marker object per session id (jti) in the bucket, so every instance sees it. Markers for sessions that have expired
    are harmless. A miss is cached for REVOKE_CACHE s (another instance's logout lands within that); this instance's own logouts are immediate."""
    REVOKE_CACHE = 30

    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock
        self._local, self._miss = set(), {}

    @staticmethod
    def _key(jti):
        return REVOKED_PREFIX + hashlib.sha256(jti.encode()).hexdigest() + ".json"

    def revoke(self, jti, exp):
        self._local.add(jti)
        self.store.put_json(self._key(jti), {"revoked_at": int(self.clock()), "exp": exp})

    def is_revoked(self, jti):
        if not jti:
            return False
        if jti in self._local:
            return True
        now = self.clock()
        if self._miss.get(jti, -1e18) > now - self.REVOKE_CACHE:
            return False
        if self.store.exists(self._key(jti)):
            self._local.add(jti)
            return True
        if len(self._miss) > 5000:
            self._miss.clear()
        self._miss[jti] = now
        return False


class Auth:
    def __init__(self, allowlist, oauth, dev_trust=False, revocations=None):
        self.allowlist, self.oauth, self.dev_trust = allowlist, oauth, dev_trust
        self.revocations = revocations or Revocations(allowlist.store, oauth.clock)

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
            if self.revocations.is_revoked(c.get("jti")):
                raise HTTPException(401, REFUSALS["revoked"], headers={"Set-Cookie": f"{SESSION_COOKIE}=; Max-Age=0; Path=/; HttpOnly; Secure; SameSite=Lax"})
            entry = self.allowlist.lookup(email)
            # Re-applied on every request: removing/deactivating an entry, or dropping its external flag, ends the session.
            why = decide(email, verified, hd, entry, iat=c.get("iat"))
            if why:
                raise HTTPException(401, REFUSALS.get(why, REFUSALS["not_listed"]),
                                    headers={"Set-Cookie": f"{SESSION_COOKIE}=; Max-Age=0; Path=/; HttpOnly; Secure; SameSite=Lax"})
        return {"email": email.lower(), "role": entry["role"], "site": entry.get("site", "EHRC")}
