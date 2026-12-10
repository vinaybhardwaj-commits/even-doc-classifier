"""Sign-in: Google ID token verification and the GCS-held allowlist."""
import os, time, logging
from fastapi import HTTPException, Request

log = logging.getLogger("mrd.auth")
ROLES = ("scanner", "reviewer", "admin")
ALLOWLIST_KEY = "config/allowlist.json"


def google_verifier(client_id):
    def verify(token):
        from google.oauth2 import id_token
        from google.auth.transport import requests as grequests
        info = id_token.verify_oauth2_token(token, grequests.Request(), client_id)
        if not info.get("email_verified"):
            raise ValueError("email not verified")
        return info["email"]
    return verify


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


class Auth:
    def __init__(self, allowlist, verifier, dev_trust=False):
        self.allowlist, self.verifier, self.dev_trust = allowlist, verifier, dev_trust

    def user(self, request: Request):
        email = None
        authz = request.headers.get("authorization", "")
        tok = request.headers.get("x-id-token") or (authz[7:] if authz.lower().startswith("bearer ") else "")
        if self.dev_trust and request.headers.get("x-dev-email"):
            email = request.headers["x-dev-email"]
        elif tok:
            try:
                email = self.verifier(tok)
            except Exception:
                raise HTTPException(401, "Your sign-in has expired or is not valid. Please sign in again.")
        else:
            raise HTTPException(401, "Please sign in with your Google account.")
        u = self.allowlist.lookup(email)
        if not u:
            raise HTTPException(403, "This Google account is not on the approved list. Please ask the Even records team to add it.")
        return {"email": email.lower(), "role": u["role"], "site": u.get("site", "EHRC")}
