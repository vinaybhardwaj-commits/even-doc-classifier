"""Google Identity Services sign-in: ID token verification with locally generated RSA keys/JWKS (no network), nonce binding, CSRF/origin
checks, the decide() rules, and session rules."""
import time, json, base64
import pytest
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from mrdcommon.store import MemoryStore
from upload.app import create_app
from upload.fake_google import FakeGoogle
from upload import auth as A
from tests.mrd.conftest import allow, hdr

STAFF, VENDOR = "staff@even.in", "vendor@gmail.test"
J = 'test-jwt-secret-0123456789-abcdefghijklmnop'
ORIGIN = "https://svc.example.test"
USERS = [{"email": STAFF, "role": "scanner", "site": "EHRC"},
         {"email": VENDOR, "role": "scanner", "site": "EHRC", "external": True},
         {"email": "plain@gmail.test", "role": "scanner", "site": "EHRC"},                    # on the list but NOT external
         {"email": "off@gmail.test", "role": "scanner", "site": "EHRC", "external": True, "active": False}]


@pytest.fixture
def env():
    store, fg = MemoryStore(), FakeGoogle()
    allow(store, USERS)
    now = [time.time()]
    oauth = fg.oauth(clock=lambda: now[0])
    app = create_app(store=store, oauth=oauth, trigger=lambda b: True, dev_trust=False, service_origins=[ORIGIN])
    app.state.auth.allowlist.clock = lambda: now[0]
    c = TestClient(app, base_url=ORIGIN, headers={"X-Requested-With": "mrd"}, follow_redirects=False)
    return c, fg, store, now, app


def with_cookie(c, value):
    c.cookies.clear(); c.cookies.set(A.SESSION_COOKIE, value)
    return c.get("/api/me")


def config(c):
    r = c.get("/auth/config")
    assert r.status_code == 200 and r.json()["configured"] is True
    return r, r.json()["nonce"]


def post(c, cred, headers=None):
    return c.post("/auth/google/idtoken", json={"credential": cred}, headers={"Origin": ORIGIN, **(headers or {})})


def sign_in(c, fg, email, hd=None, nonce="auto", headers=None, **tok):
    """What the page does: GET /auth/config (nonce + cookie), GIS signs the nonce into the token, POST it."""
    _, n = config(c)
    return post(c, fg.token(email, hd=hd, nonce=n if nonce == "auto" else nonce, **tok), headers)


def signed_in(r):
    return r.status_code == 200 and any(h.startswith(A.SESSION_COOKIE + "=") and "Max-Age=0" not in h for h in r.headers.get_list("set-cookie"))


MSG = A.REFUSALS["not_listed"]


def refused(r, reason=None):
    assert r.status_code in (403, 503), r.text
    assert not any(h.startswith(A.SESSION_COOKIE + "=") and "Max-Age=0" not in h for h in r.headers.get_list("set-cookie"))
    if reason:
        assert r.json()["error"] == A.REFUSALS[reason]


def resign(tok_claims_edit, fg, c):
    """A token whose payload was edited and then re-signed with the real key (so only the claim under test is wrong)."""
    _, n = config(c)
    h, b, _ = fg.token(VENDOR, nonce=n).split(".")
    body = json.loads(A._b64d(b)); body = tok_claims_edit(body)
    nb = A._b64e(json.dumps(body).encode())
    return f"{h}.{nb}.{A._b64e(fg.key.sign(f'{h}.{nb}'.encode(), padding.PKCS1v15(), hashes.SHA256()))}"


# ---- /auth/config + nonce cookie -------------------------------------------------------------------------------------------------------
def test_config_gives_client_id_nonce_and_strict_cookie(env):
    c, fg, *_ = env
    r, n = config(c)
    assert r.json()["client_id"] == fg.client_id and len(n) == 64 and int(n, 16) >= 0           # 32 random bytes, hex
    ck = r.headers["set-cookie"]
    assert ck.startswith(f"{A.NONCE_COOKIE}={n}.") and "HttpOnly" in ck and "Secure" in ck and "SameSite=strict" in ck and "Max-Age=600" in ck and "Path=/auth/google" in ck
    assert config(c)[1] != n and r.headers["cache-control"] == "no-store"


def test_nonce_cookie_is_signed_and_expires(env):
    c, fg, store, now, app = env
    o = app.state.auth.oauth
    _, ck = o.new_nonce()
    assert o.read_nonce(ck) is not None
    n, exp, sig = ck.split(".")
    assert o.read_nonce(f"{n}.{int(exp) + 999}.{sig}") is None and o.read_nonce(f"{n}.{exp}.{sig[:-2]}AA") is None and o.read_nonce("junk") is None
    other = fg.oauth(jwt_secret="another-jwt-secret-0123456789-abcdefghijklm", clock=lambda: now[0])
    assert other.read_nonce(ck) is None
    now[0] += 601
    assert o.read_nonce(ck) is None
    _, n = config(c); tok = fg.token(VENDOR, nonce=n); now[0] += 601
    refused(post(c, tok), "verify")                                                          # cookie expired (and Google's token is old too)


# ---- allowed ---------------------------------------------------------------------------------------------------------------------------
def test_valid_staff_token_signs_in_and_cookie_attributes(env):
    c, fg, *_ = env
    r = sign_in(c, fg, STAFF, hd="even.in")
    ck = [h for h in r.headers.get_list("set-cookie") if h.startswith(A.SESSION_COOKIE)][0]
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert "HttpOnly" in ck and "Secure" in ck and "SameSite=lax" in ck and "Path=/" in ck and f"Max-Age={8*3600}" in ck
    assert any(h.startswith(A.NONCE_COOKIE + "=") and "Max-Age=0" in h for h in r.headers.get_list("set-cookie"))      # nonce spent
    assert c.get("/api/me").json()["email"] == STAFF
    claims = A.verify_hs256(c.cookies.get(A.SESSION_COOKIE), J, "mrd-upload", time.time())
    assert claims["aud"] == "mrd-upload" and claims["hd"] == "even.in" and claims["exp"] - claims["iat"] == 8 * 3600


def test_external_with_external_flag_allowed(env):
    c, fg, *_ = env
    assert signed_in(sign_in(c, fg, VENDOR))
    assert c.get("/api/me").json() == {"email": VENDOR, "role": "scanner", "site": "EHRC"}


def test_audience_may_be_a_list_containing_client_id(env):
    c, fg, *_ = env
    assert signed_in(sign_in(c, fg, VENDOR, aud=[fg.client_id, "other"], azp=fg.client_id))
    refused(sign_in(c, fg, VENDOR, aud=[fg.client_id, "other"]), "verify")                    # no azp
    refused(sign_in(c, fg, VENDOR, aud=[fg.client_id, "other"], azp="other"), "verify")


# ---- refused: token verification -------------------------------------------------------------------------------------------------------
def test_wrong_aud_wrong_iss_expired_bad_alg(env):
    c, fg, *_ = env
    refused(sign_in(c, fg, VENDOR, aud="eta-prod-client.apps.example"), "verify")          # e.g. ETA's own token
    refused(sign_in(c, fg, VENDOR, iss="https://evil.example"), "verify")
    refused(sign_in(c, fg, VENDOR, exp_in=-120), "verify")
    refused(sign_in(c, fg, VENDOR, alg="HS256"), "verify")
    assert signed_in(sign_in(c, fg, VENDOR, iss="accounts.google.com"))                      # Google's other documented issuer form


def test_bad_signature(env):
    c, fg, *_ = env
    other = FakeGoogle(); refused(sign_in(c, fg, VENDOR, key=other.key), "verify")          # signed by a key Google does not publish
    _, n = config(c); t = fg.token(VENDOR, nonce=n)
    h, b, sg = t.split(".")
    refused(post(c, f"{h}.{b}.{sg[:-4]}AAAA"), "verify")
    tampered = A._b64e(json.dumps({**json.loads(A._b64d(b)), "email": STAFF, "hd": "even.in"}).encode())
    refused(post(c, f"{h}.{tampered}.{sg}"), "verify")


def test_unknown_kid_refreshes_jwks_once(env):
    c, fg, store, now, app = env
    calls = []
    o = app.state.auth.oauth
    real = o._fetch
    o._fetch = lambda: calls.append(1) or real()
    assert signed_in(sign_in(c, fg, VENDOR))                                                # first use: fetch
    assert len(calls) == 1
    assert signed_in(sign_in(c, fg, VENDOR))                                                # cached
    assert len(calls) == 1
    fg.kid = "k2"                                                                           # Google rotates: new kid, new key in the JWKS
    refused(sign_in(c, fg, VENDOR), "verify")                                               # forced refreshes are throttled to one per 60 s
    assert len(calls) == 1
    now[0] += 61
    assert signed_in(sign_in(c, fg, VENDOR))
    assert len(calls) == 2                                                                  # unknown kid -> one forced refresh
    refused(sign_in(c, fg, VENDOR, kid="never-published"), "verify")
    assert len(calls) == 2                                                                  # throttled again


def test_jwks_cache_expires_after_an_hour(env):
    c, fg, store, now, app = env
    calls = []; o = app.state.auth.oauth; real = o._fetch; o._fetch = lambda: calls.append(1) or real()
    sign_in(c, fg, VENDOR); now[0] += 3601; sign_in(c, fg, VENDOR)
    assert len(calls) == 2


def test_clock_skew_and_iat(env):
    c, fg, store, now, _ = env
    assert signed_in(sign_in(c, fg, VENDOR, exp_in=-30))                                     # Google's exp 30 s ago: inside the 60 s leeway
    c.cookies.clear()
    refused(sign_in(c, fg, VENDOR, exp_in=-90), "verify")
    for off, ok in ((30, True), (120, False)):                                              # iat in the future beyond leeway
        c.cookies.clear()
        r = post(c, resign(lambda b: {**b, "iat": int(now[0]) + off}, fg, c))
        assert signed_in(r) if ok else r.status_code == 403
    no_iat = {"email": VENDOR, "aud": "mrd-upload", "exp": now[0] + 100}
    assert with_cookie(c, A.sign_hs256(no_iat, J)).status_code == 401                        # session without iat
    assert with_cookie(c, A.sign_hs256({**no_iat, "iat": now[0] + 500}, J)).status_code == 401


def test_strict_base64_signature_not_malleable(env):
    c, fg, *_ = env
    _, n = config(c); tok = fg.token(VENDOR, nonce=n)
    refused(post(c, tok + "!"), "verify")
    refused(post(c, tok + "="), "verify")
    with pytest.raises(ValueError): A._b64d("QQ==")
    with pytest.raises(ValueError): A._b64d("QR")                                           # non-canonical trailing bits
    assert A._b64d("QQ") == b"A"


def test_malformed_bodies_refused(env):
    c, fg, *_ = env
    config(c)
    for body in ({}, {"credential": ""}, {"credential": 5}, {"credential": "a.b"}, [1], "x"):
        refused(c.post("/auth/google/idtoken", json=body, headers={"Origin": ORIGIN}), "verify")
    refused(c.post("/auth/google/idtoken", content=b"not json", headers={"Origin": ORIGIN, "Content-Type": "application/json"}), "verify")


# ---- refused: nonce --------------------------------------------------------------------------------------------------------------------
def test_missing_or_mismatched_nonce_refused(env):
    c, fg, *_ = env
    refused(sign_in(c, fg, VENDOR, nonce=None), "verify")                                    # token has no nonce claim
    refused(sign_in(c, fg, VENDOR, nonce="0" * 64), "verify")                                # token nonce differs from the cookie's
    refused(sign_in(c, fg, VENDOR, nonce=""), "verify")
    _, n = config(c); tok = fg.token(VENDOR, nonce=n)
    c.cookies.clear()
    refused(post(c, tok), "verify")                                                          # right token, no nonce cookie
    config(c)                                                                                # a different page's nonce cookie
    refused(post(c, tok), "verify")
    assert c.get("/api/me").status_code == 401


def test_nonce_is_single_use(env):
    c, fg, *_ = env
    _, n = config(c); tok = fg.token(VENDOR, nonce=n)
    ck = c.cookies.get(A.NONCE_COOKIE)
    assert signed_in(post(c, tok))
    c.cookies.clear(); c.cookies.set(A.NONCE_COOKIE, ck, path="/auth/google")                # a replay that kept the old cookie
    refused(post(c, tok), "verify")                                                          # the server remembers the spent nonce
    r = sign_in(c, fg, "stranger@gmail.test")                                               # a refusal clears the cookie
    assert any(h.startswith(A.NONCE_COOKIE + "=") and "Max-Age=0" in h for h in r.headers.get_list("set-cookie"))


def test_logout_revokes_session_server_side_across_instances(env):
    c, fg, store, now, app = env
    sign_in(c, fg, VENDOR); tok = c.cookies.get(A.SESSION_COOKIE)
    assert c.get("/api/me").status_code == 200
    c.post("/auth/logout")
    assert with_cookie(c, tok).status_code == 401                                          # a copied cookie is dead
    assert any(k.startswith(A.REVOKED_PREFIX) for k in store.list(A.REVOKED_PREFIX))
    other = create_app(store=store, oauth=fg.oauth(clock=lambda: now[0]), dev_trust=False, service_origins=[ORIGIN])   # another instance, same bucket
    oc = TestClient(other, base_url=ORIGIN, headers={"X-Requested-With": "mrd"}); oc.cookies.set(A.SESSION_COOKIE, tok)
    assert oc.get("/api/me").status_code == 401
    c.cookies.clear(); assert signed_in(sign_in(c, fg, VENDOR)) and c.get("/api/me").status_code == 200       # signing in again works


# ---- refused: CSRF / origin -------------------------------------------------------------------------------------------------------------
def test_missing_requested_with_is_403(env):
    c, fg, *_ = env
    _, n = config(c); tok = fg.token(VENDOR, nonce=n)
    bare = TestClient(c.app, base_url=ORIGIN); bare.cookies.update(c.cookies)
    r = bare.post("/auth/google/idtoken", json={"credential": tok}, headers={"Origin": ORIGIN})
    assert r.status_code == 403 and "X-Requested-With" in r.json()["error"]
    assert not signed_in(r)


def test_foreign_or_missing_origin_refused(env):
    c, fg, *_ = env
    _, n = config(c); tok = fg.token(VENDOR, nonce=n)
    refused(c.post("/auth/google/idtoken", json={"credential": tok}, headers={"Origin": "https://evil.example"}), "verify")
    refused(c.post("/auth/google/idtoken", json={"credential": tok}), "verify")              # no Origin header at all
    refused(c.post("/auth/google/idtoken", json={"credential": tok}, headers={"Origin": "null"}), "verify")
    _, n = config(c)                                                                          # the refusals above spent the nonce cookie
    assert signed_in(post(c, fg.token(VENDOR, nonce=n), {"Origin": ORIGIN + "/"}))                                  # trailing slash tolerated, same origin


# ---- refused: the decide() rules (unchanged) ---------------------------------------------------------------------------------------------
def test_even_email_without_hd_refused(env):
    refused(sign_in(env[0], env[1], STAFF, hd=None), "not_workspace")


def test_hd_even_with_another_domain_refused(env):
    c, fg, store, *_ = env
    allow(store, USERS + [{"email": "x@other.test", "role": "scanner", "site": "EHRC"}])
    refused(sign_in(c, fg, "x@other.test", hd="even.in"), "not_external")                   # hd alone never grants access


def test_external_not_on_allowlist_or_not_flagged_refused(env):
    c, fg, *_ = env
    refused(sign_in(c, fg, "stranger@gmail.test"), "not_listed")
    refused(sign_in(c, fg, "plain@gmail.test"), "not_external")


def test_unverified_email_refused(env):
    refused(sign_in(env[0], env[1], VENDOR, verified=False), "unverified_email")


def test_inactive_refused(env):
    refused(sign_in(env[0], env[1], "off@gmail.test"), "inactive")


def test_refusal_messages_do_not_reveal_which_rule(env):
    c, fg, *_ = env
    msgs = {sign_in(c, fg, e, hd=h).json()["error"] for e, h in (("stranger@gmail.test", None), ("plain@gmail.test", None), (STAFF, None), ("off@gmail.test", None))}
    assert msgs == {MSG}


@pytest.mark.parametrize("val", ["false", "False", 0, None, "no", ""])
def test_active_must_be_true_boolean(env, val):
    c, fg, store, now, _ = env
    allow(store, [dict(u, active=val) if u["email"] == VENDOR else u for u in USERS]); now[0] += 61
    refused(sign_in(c, fg, VENDOR), "inactive")
    allow(store, [dict(u, active=True) if u["email"] == VENDOR else u for u in USERS]); now[0] += 61
    assert signed_in(sign_in(c, fg, VENDOR))


def test_sessions_valid_after_blocks_older_sessions_and_sign_in_flow(env):
    c, fg, store, now, _ = env
    sign_in(c, fg, VENDOR); old = c.cookies.get(A.SESSION_COOKIE)
    assert c.get("/api/me").status_code == 200
    cut = dt_iso(now[0] + 10)
    allow(store, [dict(u, sessions_valid_after=cut) if u["email"] == VENDOR else u for u in USERS]); now[0] += 61
    assert with_cookie(c, old).status_code == 401                                          # the copied token is dead after the cut-off
    c.cookies.clear(); assert signed_in(sign_in(c, fg, VENDOR))                             # a fresh sign-in (iat after the cut-off) works
    assert c.get("/api/me").status_code == 200
    allow(store, [dict(u, sessions_valid_after="garbage") if u["email"] == VENDOR else u for u in USERS]); now[0] += 61
    assert c.get("/api/me").status_code == 401                                             # unparseable value fails closed


def test_non_ascii_email_refused(env):
    c, fg, store, *_ = env
    assert "\u212a".lower() == "k"
    allow(store, USERS + [{"email": "k@gmail.test", "role": "scanner", "site": "EHRC", "external": True}])
    refused(sign_in(c, fg, "\u212a@gmail.test"), "bad_email")
    assert A.decide("\u212a@gmail.test", True, None, {"external": True}) == "bad_email"


# ---- fail closed -----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("missing", ["client_id", "jwt_secret", "short_secret"])
def test_missing_config_fails_closed(missing):
    fg = FakeGoogle()
    kw = dict(client_id=fg.client_id, jwt_secret="j" * 40)
    if missing == "short_secret": kw["jwt_secret"] = "j" * 31
    else: kw[missing] = ""
    o = A.GoogleOAuth(kw["client_id"], kw["jwt_secret"], fetch_jwks=fg.jwks)
    store = MemoryStore(); allow(store, USERS)
    c = TestClient(create_app(store=store, oauth=o, dev_trust=False, service_origins=[ORIGIN]), base_url=ORIGIN, headers={"X-Requested-With": "mrd"}, follow_redirects=False)
    assert c.get("/auth/status").json() == {"configured": False}
    assert c.get("/auth/config").json() == {"configured": False} and A.NONCE_COOKIE not in c.get("/auth/config").headers.get("set-cookie", "")
    r = post(c, fg.token(VENDOR, nonce="a" * 64)); refused(r, "config"); assert r.status_code == 503


def test_no_dev_fallback_unless_flag(env):
    c, *_ = env
    assert c.get("/api/me", headers={"X-Dev-Email": VENDOR}).status_code == 401


def test_code_flow_is_gone_and_no_client_secret_anywhere(env, monkeypatch):
    c, fg, *_ = env
    assert c.get("/auth/google/start?who=staff").status_code == 404 and c.get("/auth/google/callback?code=x&state=y").status_code == 404
    assert c.get("/auth/status").json() == {"configured": True}
    import inspect
    src = inspect.getsource(A) + inspect.getsource(create_app)
    assert "client_secret" not in src.lower() and "CLIENT_SECRET" not in src
    with pytest.raises(TypeError): A.GoogleOAuth(fg.client_id, "s", "j" * 40, exchange=None, client_secret="x")


# ---- page + headers ----------------------------------------------------------------------------------------------------------------------
def test_page_uses_gis_and_posts_credential(env):
    c, *_ = env
    page = c.get("/").text + c.get("/static/app.js").text
    assert "https://accounts.google.com/gsi/client" in page and "renderButton" in page and "/auth/google/idtoken" in page
    assert "ux_mode:'popup'" in page and "hd:'even.in'" in page and "nonce:cfg.nonce" in page and "JSON.stringify({credential:resp.credential})" in page
    assert "'X-Requested-With':'mrd'" in page and "/auth/google/start" not in page and "auth_error" not in page


def test_csp_allows_only_gis_paths(env):
    c, *_ = env
    for path in ("/", "/healthz", "/auth/config"):
        csp = c.get(path).headers["content-security-policy"]
        assert "https://accounts.google.com/gsi/client" in csp and "frame-src https://accounts.google.com/gsi/;" in csp
        assert "https://accounts.google.com/gsi/style" in csp and "frame-ancestors 'none'" in csp
        assert "accounts.google.com " not in csp.replace("https://accounts.google.com/gsi", "") and "*" not in csp
        assert "https://accounts.google.com;" not in csp and "https://accounts.google.com " not in csp


# ---- session -----------------------------------------------------------------------------------------------------------------------------
def test_session_wrong_audience_expiry_signature(env):
    c, fg, store, now, app = env
    o, secret = app.state.auth.oauth, "test-jwt-secret-0123456789-abcdefghijklmnop"
    good = {"email": VENDOR, "aud": "mrd-upload", "iat": now[0], "exp": now[0] + 100}
    assert with_cookie(c, A.sign_hs256(good, secret)).status_code == 200
    for bad in ({**good, "aud": "counsel"}, {**good, "exp": now[0] - 1}):
        c.cookies.clear(); assert with_cookie(c, A.sign_hs256(bad, secret)).status_code == 401
    c.cookies.clear(); assert with_cookie(c, A.sign_hs256(good, "other-secret-0123456789-abcdefghijklmnopq")).status_code == 401
    c.cookies.clear(); assert c.get("/api/me", headers={"Authorization": "Bearer " + A.sign_hs256(good, secret)}).status_code == 401   # only the cookie counts


def test_session_expires_after_8h(env):
    c, fg, store, now, _ = env
    sign_in(c, fg, VENDOR)
    assert c.get("/api/me").status_code == 200
    now[0] += 8 * 3600 + 1
    assert c.get("/api/me").status_code == 401


def test_deactivating_or_removing_entry_ends_session_next_request(env):
    c, fg, store, now, _ = env
    sign_in(c, fg, VENDOR)
    assert c.get("/api/me").status_code == 200
    allow(store, [dict(u, active=False) if u["email"] == VENDOR else u for u in USERS]); now[0] += 61         # allowlist reload is 60 s
    r = c.get("/api/me"); assert r.status_code == 401 and "Max-Age=0" in r.headers["set-cookie"]
    c.cookies.clear(); allow(store, USERS); now[0] += 61
    sign_in(c, fg, VENDOR); assert c.get("/api/me").status_code == 200
    allow(store, [u for u in USERS if u["email"] != VENDOR]); now[0] += 61
    assert c.get("/api/me").status_code == 401


def test_dropping_external_flag_ends_session(env):
    c, fg, store, now, _ = env
    sign_in(c, fg, VENDOR)
    allow(store, [dict(u, external=False) if u["email"] == VENDOR else u for u in USERS]); now[0] += 61
    assert c.get("/api/me").status_code == 401


def test_staff_session_without_hd_in_cookie_refused(env):
    c, _, store, now, app = env
    ck = A.sign_hs256({"email": STAFF, "aud": "mrd-upload", "iat": now[0], "exp": now[0] + 100}, "test-jwt-secret-0123456789-abcdefghijklmnop")           # no hd claim
    assert with_cookie(c, ck).status_code == 401


def test_logout_clears_cookie(env):
    c, fg, *_ = env
    sign_in(c, fg, VENDOR)
    r = c.post("/auth/logout")
    assert r.status_code == 200 and "Max-Age=0" in r.headers["set-cookie"]
    assert c.get("/api/me").status_code == 401


# ---- CSRF ------------------------------------------------------------------------------------------------------------------------------------
def test_post_without_requested_with_is_403(env):
    c, fg, *_ = env
    sign_in(c, fg, VENDOR)
    bare = TestClient(c.app, base_url="https://svc.example.test"); bare.cookies.update(c.cookies)          # same session cookie, no X-Requested-With
    assert bare.post("/api/batches", json={}).status_code == 403
    assert bare.post("/auth/logout").status_code == 403
    assert bare.post("/auth/google/idtoken", json={}).status_code == 403
    assert bare.put("/__x", content=b"").status_code == 403
    assert bare.get("/api/me").status_code == 200                                              # GET is unaffected
    assert c.post("/api/batches", json={}).status_code == 200
    assert bare.post("/api/batches", json={}, headers={"X-Requested-With": "XMLHttpRequest"}).status_code == 403


# ---- fix round 1 -----------------------------------------------------------------------------------------------------------------------------
def dt_iso(t):
    import datetime
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat()


def test_r1_session_ttl_is_8h():                                                        # defect 2
    assert A.SESSION_TTL == 8 * 3600


def test_r1_jwt_secret_needs_32_bytes():                                                # defect 5
    fg = FakeGoogle()
    mk = lambda j: A.GoogleOAuth(fg.client_id, j, fetch_jwks=fg.jwks)
    assert not mk("x" * 31).configured() and mk("x" * 32).configured()
    with pytest.raises(ValueError): mk("x" * 31).sign_session(VENDOR, None)
    assert mk("x" * 31).read_session(A.sign_hs256({"email": VENDOR, "aud": "mrd-upload", "iat": 1, "exp": time.time() + 99}, "x" * 32)) is None


def test_g1_busy_message_flag_note_and_page_retry(env):
    from tests.mrd.test_units import _two_batches
    c, fg, store, now, app = env
    data = b"%PDF-1.4 busy"; sha = __import__("hashlib").sha256(data).hexdigest()
    a, b = _two_batches(store, data)
    store.put_json(f"inbox/claims/{sha}.json", {"batch_id": a, "promoted": False, "claimed_at": __import__("upload.batches", fromlist=["now"]).now()})   # A holds a fresh claim
    store.put_json("config/allowlist.json", {"users": USERS})
    # operator of batch b is whoever _two_batches used; drive it through the API with a dev-trusted client instead
    from upload.app import create_app
    dev = TestClient(create_app(store=store, oauth=fg.oauth(), trigger=lambda x: False, dev_trust=True, service_origins=["https://s"]),
                     base_url="https://svc.example.test", headers={"X-Requested-With": "mrd"})
    op = store.get_json(f"inbox/batches/{b}/manifest.json")["operator"]
    allow(store, USERS + [{"email": op, "role": "admin", "site": "EHRC"}])
    r = dev.post(f"/api/batches/{b}/files/{sha}/done", headers={"X-Dev-Email": op})
    assert r.status_code == 409 and r.json()["busy"] is True and "try again in 10 minutes" in r.json()["error"]
    assert dev.post(f"/api/batches/{b}/close", headers={"X-Dev-Email": op}).json()["needs_attention"] == 1
    f = dev.get(f"/api/batches/{b}", headers={"X-Dev-Email": op}).json()["files"][0]
    assert f["status"] == "uploading" and "try again in 10 minutes" in f["note"]
    page = dev.get("/").text + dev.get("/static/app.js").text
    assert "e.busy" in page and "finish(f,row,sha)" in page and "Busy: try again in 10 minutes" in page
    assert "retry(()=>{row.busy=true;finish(f,row,sha);})" in page      # busy retry calls /done only, never re-uploads


def test_no_inline_script_and_no_unsafe_inline_in_script_src(env):
    import re
    c, *_ = env
    page = c.get("/").text
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", page) and not re.search(r"\son[a-z]+=", page)
    assert c.get("/static/app.js").status_code == 200
    assert "'unsafe-inline'" not in c.get("/").headers["content-security-policy"].split("script-src")[1].split(";")[0]
