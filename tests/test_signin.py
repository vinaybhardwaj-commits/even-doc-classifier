"""Server-side Google sign-in: ETA section 6.4 cases translated, plus vendor/external, CSRF and session rules. No network: FakeGoogle is the JWKS and token endpoint."""
import time
from urllib.parse import urlparse, parse_qs
import pytest
from fastapi.testclient import TestClient
from common.store import MemoryStore
from upload.app import create_app
from upload.fake_google import FakeGoogle
from upload import auth as A
from tests.conftest import allow, hdr

STAFF, VENDOR = "staff@even.in", "vendor@gmail.test"
J = 'test-jwt-secret-0123456789-abcdefghijklmnop'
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
    app = create_app(store=store, oauth=oauth, trigger=lambda b: True, dev_trust=False, service_origins=["https://svc.example.test"])
    app.state.auth.allowlist.clock = lambda: now[0]
    c = TestClient(app, base_url="https://svc.example.test", headers={"X-Requested-With": "mrd"}, follow_redirects=False)
    return c, fg, store, now, app


def with_cookie(c, value):
    c.cookies.clear(); c.cookies.set(A.SESSION_COOKIE, value)
    return c.get("/api/me")


def start(c, who="vendor"):
    r = c.get(f"/auth/google/start?who={who}")
    assert r.status_code == 302
    q = parse_qs(urlparse(r.headers["location"]).query)
    return r, q, q["state"][0]


def sign_in(c, fg, email, hd=None, **tok):
    _, _, state = start(c)
    code = fg.code_for(email=email, hd=hd, **tok)
    return c.get(f"/auth/google/callback?code={code}&state={state}")


def signed_in(r):
    return A.SESSION_COOKIE + "=" in r.headers.get("set-cookie", "") and "Max-Age=0" not in r.headers.get("set-cookie", "").split(A.SESSION_COOKIE)[-1][:200]


def refused(r, reason):
    assert r.status_code == 200 and f"auth_error={reason}" in r.text
    assert not any(h.startswith(A.SESSION_COOKIE + "=") and "Max-Age=0" not in h for h in r.headers.get_list("set-cookie"))


# ---- start ---------------------------------------------------------------------------------------------------------------------------
def test_start_sets_state_cookie_and_google_url(env):
    c, *_ = env
    r, q, state = start(c, "staff")
    assert len(state) == 32 and int(state, 16) >= 0                                         # 16 random bytes, hex
    ck = r.headers["set-cookie"]
    assert f"{A.STATE_COOKIE}={state}" in ck and "HttpOnly" in ck and "Secure" in ck and "SameSite=lax" in ck and "Path=/auth/google" in ck and "Max-Age=600" in ck
    assert q["hd"] == ["even.in"] and q["scope"] == ["openid email profile"] and q["prompt"] == ["select_account"] and q["access_type"] == ["online"]
    assert q["redirect_uri"] == [A.DEFAULT_REDIRECT_URI] and q["client_id"] == [FakeGoogle().client_id] and q["response_type"] == ["code"]


def test_vendor_start_omits_hd_and_states_differ(env):
    c, *_ = env
    _, q1, s1 = start(c, "vendor"); _, q2, s2 = start(c, "vendor")
    assert "hd" not in q1 and s1 != s2


def test_redirect_uri_env_override_and_never_from_host(env, monkeypatch):
    c, fg, *_ = env
    r = c.get("/auth/google/start?who=staff", headers={"Host": "evil.example"})
    assert parse_qs(urlparse(r.headers["location"]).query)["redirect_uri"] == [A.DEFAULT_REDIRECT_URI]
    monkeypatch.setenv("GOOGLE_OAUTH_REDIRECT_URI", "https://other.example/auth/google/callback")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "cid"); monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "s"); monkeypatch.setenv("MRD_JWT_SECRET", "j")
    assert A.GoogleOAuth.from_env().redirect_uri == "https://other.example/auth/google/callback"


# ---- callback: allowed ---------------------------------------------------------------------------------------------------------------
def test_staff_with_hd_signs_in_and_cookie_attributes(env):
    c, fg, *_ = env
    r = sign_in(c, fg, STAFF, hd="even.in")
    ck = [h for h in r.headers.get_list("set-cookie") if h.startswith(A.SESSION_COOKIE)][0]
    assert r.status_code == 200 and "text/html" in r.headers["content-type"] and 'location.replace("/")' in r.text
    assert "HttpOnly" in ck and "Secure" in ck and "SameSite=lax" in ck and "Path=/" in ck and f"Max-Age={8*3600}" in ck
    assert any(h.startswith(A.STATE_COOKIE + "=") and "Max-Age=0" in h for h in r.headers.get_list("set-cookie"))      # state cleared
    assert c.get("/api/me").json()["email"] == STAFF


def test_external_vendor_on_allowlist_allowed(env):
    c, fg, *_ = env
    assert signed_in(sign_in(c, fg, VENDOR))
    assert c.get("/api/me").json() == {"email": VENDOR, "role": "scanner", "site": "EHRC"}


# ---- callback: refused (ETA 6.4) -----------------------------------------------------------------------------------------------------
def test_vendor_without_external_flag_refused(env):
    refused(sign_in(env[0], env[1], "plain@gmail.test"), "not_external")


def test_even_email_without_hd_refused(env):
    refused(sign_in(env[0], env[1], STAFF, hd=None), "not_workspace")


def test_hd_even_with_another_domain_refused(env):
    c, fg, store, *_ = env
    allow(store, USERS + [{"email": "x@other.test", "role": "scanner", "site": "EHRC"}])
    refused(sign_in(c, fg, "x@other.test", hd="even.in"), "not_external")        # hd alone never grants access


def test_unverified_email_refused(env):
    refused(sign_in(env[0], env[1], VENDOR, verified=False), "unverified_email")


def test_not_listed_and_inactive_refused(env):
    refused(sign_in(env[0], env[1], "stranger@gmail.test"), "not_listed")
    refused(sign_in(env[0], env[1], "off@gmail.test"), "inactive")


def test_wrong_audience_expired_issuer_alg_refused(env):
    c, fg, *_ = env
    refused(sign_in(c, fg, VENDOR, aud="eta-prod-client.apps.example"), "verify")          # e.g. ETA's own token
    refused(sign_in(c, fg, VENDOR, exp_in=-120), "verify")
    refused(sign_in(c, fg, VENDOR, iss="https://evil.example"), "verify")
    refused(sign_in(c, fg, VENDOR, alg="HS256"), "verify")
    other = FakeGoogle(); refused(sign_in(c, fg, VENDOR, key=other.key), "verify")          # signed by a key Google does not publish


def test_unknown_code_refused(env):
    c, *_ = env
    _, _, state = start(c)
    refused(c.get(f"/auth/google/callback?code=nope&state={state}"), "verify")


def test_state_mismatch_missing_cookie_missing_state(env):
    c, fg, *_ = env
    _, _, state = start(c)
    code = fg.code_for(email=VENDOR)
    refused(c.get(f"/auth/google/callback?code={code}&state={'0' * 32}"), "state")
    c.cookies.clear()
    refused(c.get(f"/auth/google/callback?code={code}&state={state}"), "state")             # no state cookie
    start(c)
    refused(c.get(f"/auth/google/callback?code={code}"), "state")                          # no state param
    assert c.get("/api/me").status_code == 401


def test_state_is_single_use_and_cleared_first(env):
    c, fg, *_ = env
    _, _, state = start(c)
    r = c.get(f"/auth/google/callback?code=bad&state={state}")                              # fails verification...
    assert any(h.startswith(A.STATE_COOKIE + "=") and "Max-Age=0" in h for h in r.headers.get_list("set-cookie"))   # ...but the state is cleared
    c.cookies.clear()


def test_google_error_param_refused(env):
    c, *_ = env
    _, _, state = start(c)
    refused(c.get(f"/auth/google/callback?error=access_denied&state={state}"), "denied")


# ---- fail closed -----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("missing", ["client_id", "client_secret", "jwt_secret"])
def test_missing_config_fails_closed(missing):
    fg = FakeGoogle()
    kw = dict(client_id=fg.client_id, client_secret="s", jwt_secret="j" * 40); kw[missing] = ""
    o = A.GoogleOAuth(kw["client_id"], kw["client_secret"], kw["jwt_secret"], exchange=fg.exchange, fetch_jwks=fg.jwks)
    store = MemoryStore(); allow(store, USERS)
    c = TestClient(create_app(store=store, oauth=o, dev_trust=False, service_origins=["https://s"]), base_url="https://svc.example.test", headers={"X-Requested-With": "mrd"}, follow_redirects=False)
    assert c.get("/auth/status").json() == {"configured": False}
    refused(c.get("/auth/google/start?who=staff"), "config")
    assert not any(h.startswith(A.STATE_COOKIE + "=") and "Max-Age=0" not in h for h in c.get("/auth/google/start").headers.get_list("set-cookie"))   # no state minted
    refused(c.get("/auth/google/callback?code=x&state=y"), "config")
    # even a perfectly valid token for a listed user mints nothing; a session signed with an empty secret verifies as nothing
    if missing == "jwt_secret":
        assert with_cookie(c, A.sign_hs256({"email": VENDOR, "aud": "mrd-upload", "iat": time.time(), "exp": time.time() + 99}, "j" * 40)).status_code == 401


def test_no_dev_fallback_unless_flag(env):
    c, *_ = env
    assert c.get("/api/me", headers={"X-Dev-Email": VENDOR}).status_code == 401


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
    assert bare.put("/__x", content=b"").status_code == 403
    assert bare.get("/api/me").status_code == 200                                              # GET is unaffected
    assert c.post("/api/batches", json={}).status_code == 200
    assert bare.post("/api/batches", json={}, headers={"X-Requested-With": "XMLHttpRequest"}).status_code == 403


def test_old_gis_path_is_gone(env):
    c, fg, *_ = env
    assert c.get("/config.js").status_code == 404
    assert c.get("/api/me", headers={"X-Id-Token": fg.token(VENDOR)}).status_code == 401
    page = c.get("/").text
    assert "gsi/client" not in page and "X-Id-Token" not in page and "config.js" not in page


# ---- fix round 1 -----------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("val", ["false", "False", 0, None, "no", ""])
def test_r1_active_must_be_true_boolean(env, val):                       # defect 1
    c, fg, store, now, _ = env
    allow(store, [dict(u, active=val) if u["email"] == VENDOR else u for u in USERS]); now[0] += 61
    refused(sign_in(c, fg, VENDOR), "inactive")
    allow(store, [dict(u, active=True) if u["email"] == VENDOR else u for u in USERS]); now[0] += 61
    assert signed_in(sign_in(c, fg, VENDOR))


def test_r1_sessions_valid_after_revokes_older_sessions(env):               # defect 2
    c, fg, store, now, _ = env
    sign_in(c, fg, VENDOR); old = c.cookies.get(A.SESSION_COOKIE)
    assert c.get("/api/me").status_code == 200
    cut = dt_iso(now[0] + 10)
    allow(store, [dict(u, sessions_valid_after=cut) if u["email"] == VENDOR else u for u in USERS]); now[0] += 61
    assert with_cookie(c, old).status_code == 401                                      # the copied token is dead after the cut-off
    c.cookies.clear(); assert signed_in(sign_in(c, fg, VENDOR))                         # a fresh sign-in (iat after the cut-off) works
    assert c.get("/api/me").status_code == 200
    allow(store, [dict(u, sessions_valid_after="garbage") if u["email"] == VENDOR else u for u in USERS]); now[0] += 61
    assert c.get("/api/me").status_code == 401                                         # unparseable value fails closed


def dt_iso(t):
    import datetime
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat()


def test_r1_session_ttl_is_8h():                                                        # defect 2
    assert A.SESSION_TTL == 8 * 3600


def test_r1_strict_base64_signature_not_malleable(env):                                 # defect 3
    c, fg, store, now, app = env
    good = A.sign_hs256({"email": VENDOR, "aud": "mrd-upload", "iat": now[0], "exp": now[0] + 100}, J)
    assert with_cookie(c, good).status_code == 200
    for bad in (good + "!", good + "=", good[:-1] + ("B" if good[-1] != "B" else "C")):
        assert with_cookie(c, bad).status_code == 401, bad
    with pytest.raises(ValueError): A._b64d("QQ==")
    with pytest.raises(ValueError): A._b64d("QR")                                       # non-canonical trailing bits
    assert A._b64d("QQ") == b"A"
    # same for an ID token's signature
    tok = fg.token(VENDOR) + "!"
    fg.codes["x"] = tok; _, _, state = start(c)
    refused(c.get(f"/auth/google/callback?code=x&state={state}"), "verify")


def test_r1_non_ascii_email_refused(env):                                               # defect 4
    c, fg, store, *_ = env
    assert "\u212a".lower() == "k"
    allow(store, USERS + [{"email": "k@gmail.test", "role": "scanner", "site": "EHRC", "external": True}])
    refused(sign_in(c, fg, "\u212a@gmail.test"), "bad_email")
    assert A.decide("\u212a@gmail.test", True, None, {"external": True}) == "bad_email"


def test_r1_jwt_secret_needs_32_bytes():                                                # defect 5
    fg = FakeGoogle()
    mk = lambda j: A.GoogleOAuth(fg.client_id, "s", j, exchange=fg.exchange, fetch_jwks=fg.jwks)
    assert not mk("x" * 31).configured() and mk("x" * 32).configured()
    with pytest.raises(ValueError): mk("x" * 31).sign_session(VENDOR, None)
    assert mk("x" * 31).read_session(A.sign_hs256({"email": VENDOR, "aud": "mrd-upload", "iat": 1, "exp": time.time() + 99}, "x" * 32)) is None


def test_r1_clock_skew_and_iat(env):                                                    # defect 7
    c, fg, store, now, _ = env
    assert signed_in(sign_in(c, fg, VENDOR, exp_in=-30))                                 # Google's exp 30 s ago: inside 60 s leeway
    c.cookies.clear()
    refused(sign_in(c, fg, VENDOR, exp_in=-90), "verify")
    for iat_off, ok in ((30, True), (120, False)):                                       # iat in the future beyond leeway
        c.cookies.clear(); _, _, state = start(c)
        orig = fg.token
        tok = orig(VENDOR)
        import json as j, base64
        h, b, sg = tok.split("."); body = j.loads(A._b64d(b)); body["iat"] = int(now[0]) + iat_off
        nb = A._b64e(j.dumps(body).encode())
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        sig = A._b64e(fg.key.sign(f"{h}.{nb}".encode(), padding.PKCS1v15(), hashes.SHA256()))
        fg.codes["y"] = f"{h}.{nb}.{sig}"
        r = c.get(f"/auth/google/callback?code=y&state={state}")
        assert (signed_in(r) if ok else "auth_error=verify" in r.text)
    no_iat = {"email": VENDOR, "aud": "mrd-upload", "exp": now[0] + 100}
    assert with_cookie(c, A.sign_hs256(no_iat, J)).status_code == 401                    # session without iat
    fut = {**no_iat, "iat": now[0] + 500}
    assert with_cookie(c, A.sign_hs256(fut, J)).status_code == 401


def test_g1_busy_message_flag_note_and_page_retry(env):
    from tests.test_units import _two_batches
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
    page = dev.get("/").text
    assert "e.busy" in page and "finish(f,row,sha)" in page and "Busy: try again in 10 minutes" in page
    assert "retry(()=>{row.busy=true;finish(f,row,sha);})" in page      # busy retry calls /done only, never re-uploads
