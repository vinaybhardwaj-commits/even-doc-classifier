import json
from tests.mrd.conftest import hdr, make_pdf, H
from mrdcommon.store import MemoryStore

RV, SC = "rev@example.test", "scan@example.test"
SHA = "a" * 64


def seed(store, key=SHA, hospital="EHRC", batch="B1", reasons=("R1:no_uhid",), part=None, n_pages=3):
    m = store.other("clinical-infra-mrd-drive-mirror")
    rec = {"schema": 1, "hospital": hospital, "sha256": key.split("#")[0], "part": part, "key": key, "batch_id": batch, "file": "EHRC/f/x.pdf", "source_folder": "EHRC/f",
           "reasons": list(reasons), "primary_reason": reasons[0], "n_pages": n_pages, "unsure_pages": [], "status": "unresolved", "flags": [], "resolver": {},
           "pages": [{"page": i, "form_code": "UNSURE" if i == 2 else "CONSENT_ANAESTHESIA", "image": f"review/pages/{key.split('#')[0]}/{i}.jpg", "identity": None} for i in range(1, n_pages + 1)],
           "identity_reads": [], "candidates": [{"individual_id": "i1", "uhid": "UHID-1", "names": ["A B"], "for": ["name: agree"], "against": [], "score": 5, "admissions": [{"ip": "IP-9", "start": "2026-01-01", "end": "2026-01-03"}]},
                                                  {"individual_id": "i2", "uhid": "UHID-2", "names": ["C D"], "for": [], "against": ["age"], "score": 1, "admissions": []}]}
    m.put_json(f"review/{hospital}/{key}.json", rec)
    for i in range(1, n_pages + 1): m.put_bytes(f"review/pages/{key.split('#')[0]}/{i}.jpg", b"\xff\xd8jpg", "image/jpeg")
    return rec


def index(store, recs, hospital="EHRC", batch="B1"):
    import csv, io
    cols = ["sha256", "key", "hospital", "batch_id", "primary_reason", "reasons", "n_pages", "source_folder", "file", "top_uhid", "top_score", "unsure_pages", "record"]
    b = io.StringIO(); w = csv.DictWriter(b, cols); w.writeheader()
    for r in recs: w.writerow({"sha256": r["sha256"], "key": r["key"], "hospital": r["hospital"], "batch_id": r["batch_id"], "primary_reason": r["primary_reason"], "reasons": ";".join(r["reasons"]),
                               "n_pages": r["n_pages"], "source_folder": r["source_folder"], "file": r["file"], "top_uhid": "UHID-1", "top_score": 5, "unsure_pages": "2", "record": ""})
    store.other("clinical-infra-mrd-drive-mirror").put_bytes(f"review/{hospital}/index/{batch}.csv", b.getvalue().encode())


def decide(client, who=RV, **body):
    body.setdefault("hospital", "EHRC"); body.setdefault("key", SHA)
    return client.post("/api/review/decide", json=body, headers=hdr(who))


def decisions(store):
    m = store.other("clinical-infra-mrd-drive-mirror")
    return [json.loads(l) for k in m.list("review/decisions/") for l in m.get_bytes(k).decode().splitlines()]


def test_only_reviewers_and_admins(client, store):
    index(store, [seed(store)])
    assert client.get("/api/review/queue", headers=hdr(SC)).status_code == 403
    assert client.get("/api/review/queue").status_code == 401
    assert client.get("/api/review/queue", headers=hdr(RV)).status_code == 200
    assert decide(client, SC, action="outside").status_code == 403
    assert client.get("/review").status_code == 200


def test_queue_filters_and_counts(client, store):
    a = seed(store, SHA, reasons=("R1:no_uhid", "form:UNSURE"), batch="B1")
    b = seed(store, "b" * 64, reasons=("a_b_conflict",), batch="B2")
    index(store, [a], batch="B1"); index(store, [b], batch="B2")
    q = lambda **p: client.get("/api/review/queue", params=p, headers=hdr(RV)).json()
    assert q()["total"] == 2 and q()["reason_counts"] == {"R1:no_uhid": 1, "a_b_conflict": 1}
    assert [i["key"] for i in q(reason="a_b_conflict")["items"]] == ["b" * 64]
    assert [i["key"] for i in q(reason="form:UNSURE")["items"]] == [SHA]       # any of a file's reasons filters, not only the lead one
    assert [i["key"] for i in q(batch="B2")["items"]] == ["b" * 64]
    assert q(hospital="EHBR")["total"] == 0 and client.get("/api/review/queue?hospital=XX", headers=hdr(RV)).status_code == 400


def test_file_view_has_signed_urls_candidates_and_proxy(client, store):
    seed(store)
    j = client.get("/api/review/file", params={"hospital": "EHRC", "key": SHA}, headers=hdr(RV)).json()
    assert len(j["record"]["pages"]) == 3 and j["record"]["pages"][0]["url"].startswith("https://signed") and len(j["record"]["candidates"]) == 2
    r = client.get("/api/review/image", params={"hospital": "EHRC", "key": SHA, "page": 1}, headers=hdr(RV))
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert client.get("/api/review/file", params={"hospital": "EHRC", "key": "../x"}, headers=hdr(RV)).status_code == 400
    assert client.get("/api/review/file", params={"hospital": "EHRC", "key": "c" * 64}, headers=hdr(RV)).status_code == 404


def test_link_writes_append_only_decision_and_settles(client, store):
    index(store, [seed(store)])
    r = decide(client, action="link", individual_id="i1", admission_ip="IP-9", note="matches wristband")
    assert r.status_code == 200 and r.json()["state"]["settled"] == "link"
    ds = decisions(store)
    assert len(ds) == 1 and ds[0]["user"] == RV and ds[0]["action"] == "link" and ds[0]["individual_id"] == "i1" and ds[0]["uhid"] == "UHID-1"
    assert ds[0]["admission_ip"] == "IP-9" and ds[0]["sha256"] == SHA and ds[0]["hospital"] == "EHRC" and ds[0]["ts"] and ds[0]["decision_id"]
    q = client.get("/api/review/queue", headers=hdr(RV)).json()
    assert q["total"] == 0 and q["open"] == 0
    assert client.get("/api/review/queue", params={"done": 1}, headers=hdr(RV)).json()["items"][0]["settled"] == "link"
    decide(client, action="note", note="second")                    # a second write is a second object: nothing is rewritten
    assert len(decisions(store)) == 2 and len(store.other("clinical-infra-mrd-drive-mirror").list("review/decisions/")) == 2


def test_not_patient_unsettles_the_link_and_validation(client, store):
    index(store, [seed(store)])
    decide(client, action="link", individual_id="i1")
    assert decide(client, action="not_patient", individual_id="i1").json()["state"]["settled"] is None
    assert client.get("/api/review/queue", headers=hdr(RV)).json()["total"] == 1
    assert decide(client, action="link", individual_id="zzz").status_code == 400           # only the candidates shown
    assert decide(client, action="link", individual_id="i1", admission_ip="IP-0").status_code == 400
    assert decide(client, action="split", split_at=1).status_code == 400 and decide(client, action="split", split_at=4).status_code == 400
    assert decide(client, action="form", page=9, form_code="X_Y").status_code == 400 and decide(client, action="form", page=2, form_code="bad code").status_code == 400
    assert decide(client, action="note").status_code == 400 and decide(client, action="delete").status_code == 400
    assert len(decisions(store)) == 2


def test_split_form_outside_actions(client, store):
    index(store, [seed(store)])
    assert decide(client, action="form", page=2, form_code="DISCHARGE_SUMMARY").json()["state"]["forms"] == {"2": "DISCHARGE_SUMMARY"}
    s = decide(client, action="split", split_at=3).json()["state"]
    assert s["splits"] == [3] and s["settled"] == "split"
    d = decisions(store)
    assert d[0]["page"] == 2 and d[0]["form_code"] == "DISCHARGE_SUMMARY" and d[1]["split_at"] == 3
    assert decide(client, action="outside", note="Manipal discharge").json()["state"]["settled"] == "outside"
    assert decisions(store)[-1]["note"] == "Manipal discharge"


def test_part_records_carry_the_part_in_the_decision(client, store):
    key = SHA + "#p3-3"
    index(store, [seed(store, key, part="p3-3", n_pages=3)])
    assert decide(client, key=key, action="link", individual_id="i2").status_code == 200
    d = decisions(store)[0]
    assert d["sha256"] == SHA and d["part"] == "p3-3"
    assert decide(client, key=key, action="split", split_at=2).status_code == 400            # a part cannot be split again


def test_decision_file_is_readable_by_the_resolver_side(client, store):
    """Contract: what the app writes passes classifier.review.decisions.check (copied here so the two repos stay in step)."""
    index(store, [seed(store)])
    decide(client, action="link", individual_id="i1", admission_ip="IP-9"); decide(client, action="form", page=2, form_code="OT_NOTES")
    for d in decisions(store):
        assert d["sha256"] and d["user"] and d["action"] in ("link", "form") and d["decision_id"] and d["ts"].endswith("Z")
        assert d["action"] != "link" or d["individual_id"]
        assert d["action"] != "form" or (isinstance(d["page"], int) and d["form_code"])


# ---- main's sign-in (cookie session, CSRF header, CSP) ----
def test_review_uses_the_session_cookie_and_csrf_header(client, store):
    index(store, [seed(store)])
    assert client.get("/api/review/queue").status_code == 401                                       # no session
    assert client.get("/api/me", headers=hdr(RV)).json()["role"] == "reviewer"                      # same session as the upload page
    r = client.post("/api/review/decide", json={"hospital": "EHRC", "key": SHA, "action": "outside"}, headers={**hdr(RV), "X-Requested-With": ""})
    assert r.status_code == 403 and decisions(store) == []                                          # CSRF lock applies to /review too
    assert decide(client, action="outside").status_code == 200


def test_review_page_is_csp_clean_and_images_allowed(client):
    r = client.get("/review")
    csp = r.headers["content-security-policy"]
    assert "https://storage.googleapis.com" in csp.split("img-src")[1].split(";")[0] and "blob:" in csp.split("img-src")[1].split(";")[0]
    assert "script-src 'self' https://accounts.google.com/gsi/client" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    html = r.text
    import re
    assert not re.search(r"<script(?![^>]*\bsrc=)", html) and not re.search(r"\son[a-z]+=", html)      # no inline script, no inline handlers
    js = client.get("/static/review.js").text
    assert "X-Requested-With" in js and "X-Id-Token" not in js and "innerHTML" in js and "esc(" in js


def test_scanner_cannot_decide_with_main_auth(client, store):
    index(store, [seed(store)])
    assert decide(client, SC, action="outside").status_code == 403
