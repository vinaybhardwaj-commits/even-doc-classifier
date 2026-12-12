import csv, io, json
from helpers import *
from classifier.review import decisions as D, records as R, apply as AP
from classifier.review.store import LocalSink
from classifier.resolver import config as C


def pg(n, uhid, name, age_sex="45/M", date="2026-07-12", ip=""):
    return {"page": n, "uhid": uhid, "ip_number": ip, "patient_name": name, "age_sex": age_sex, "hospital": HOSP, "document_date": date}


def run(rows, decisions=(), **kw):
    ov = D.Overrides(decisions)
    res = L.Resolver(reg(), C.load(), overrides=ov, **kw)
    recs, _ = res.resolve([{"file": f, "batch": b, "row": r} for f, b, r in rows])
    return {r["file"]: r for r in recs}


def dec(action, sha="s", t="2026-12-12T10:00:00.000000Z", **kw):
    return {"decision_id": f"{action}-{t}-{kw.get('individual_id', '')}", "ts": t, "user": "dr.test@example.test", "hospital": "EHRC", "sha256": sha, "action": action, **kw}


MIXED = idrow(sha="m", pages=[pg(1, "UHID-100001", "Ramesh Kumar"), pg(2, "UHID-100001", "Ramesh Kumar"), pg(3, "UHID-200002", "Lakshmi Devi", "60/F")])


# ---- decision override in the resolver ----
def test_human_link_beats_model_and_is_logged():
    base = run([("f", "b", idrow(name="Totally Different"))])["f"]
    assert base["status"] == "unresolved"
    r = run([("f", "b", idrow(name="Totally Different"))], [dec("link", individual_id="i2", admission_ip="IP-55")])["f"]
    assert (r["status"], r["patient_uhid"], r["individual_id"], r["admission_ip"]) == ("linked", "UHID-200002", "i2", "IP-55")
    assert r["link_method"] == "human_review" and r["rung"] == "HUMAN" and r["decided_by"] == "dr.test@example.test" and "human_review" in r["flags"]


def test_human_link_over_an_automatic_link():
    r = run([("f", "b", idrow())], [dec("link", individual_id="i5")])["f"]      # model says i1; the human says i5
    assert r["individual_id"] == "i5" and r["link_method"] == "human_review"


def test_not_this_patient_vetoes_automatic_link():
    assert run([("f", "b", idrow())])["f"]["individual_id"] == "i1"
    r = run([("f", "b", idrow())], [dec("not_patient", individual_id="i1")])["f"]
    assert r["status"] == "unresolved" and r["patient_uhid"] is None and "human:not_this_patient" in r["reasons"]


def test_later_link_to_same_patient_beats_earlier_rejection_and_reverse():
    a = [dec("not_patient", individual_id="i1", t="2026-12-12T10:00:00.000000Z"), dec("link", individual_id="i1", t="2026-12-12T11:00:00.000000Z")]
    assert run([("f", "b", idrow())], a)["f"]["link_method"] == "human_review"
    b = [dec("link", individual_id="i1", t="2026-12-12T10:00:00.000000Z"), dec("not_patient", individual_id="i1", t="2026-12-12T11:00:00.000000Z")]
    r = run([("f", "b", idrow())], b)["f"]
    assert r["status"] == "unresolved" and r.get("link_method") != "human_review"


def test_outside_record_is_never_linked():
    r = run([("f", "b", idrow())], [dec("outside", note="Manipal bill")])["f"]
    assert r["status"] == "unresolved" and r["reasons"] == ["human:outside_record"] and r["link_method"] == "human_review" and "human_outside" in r["flags"]


def test_link_to_unknown_individual_is_ignored_and_flagged():
    r = run([("f", "b", idrow(name="Totally Different"))], [dec("link", individual_id="nope")])["f"]
    assert r["status"] == "unresolved" and "human_link_unknown_individual" in r["flags"]


def test_decision_for_another_file_does_not_apply():
    r = run([("f", "b", idrow(name="Totally Different"))], [dec("link", sha="other", individual_id="i2")])["f"]
    assert r["status"] == "unresolved"


def test_split_parts_each_relink():
    assert run([("f", "b", MIXED)])["f"]["status"] == "unresolved"                # mixed identity: not filed automatically
    recs = run([("f", "b", MIXED)], [dec("split", sha="m", split_at=3)])
    assert set(recs) == {"f#p1-2", "f#p3-3"}
    assert recs["f#p1-2"]["individual_id"] == "i1" and recs["f#p3-3"]["individual_id"] == "i2"
    assert recs["f#p3-3"]["part"] == "p3-3" and recs["f#p3-3"]["split_of"] == "f" and recs["f#p3-3"]["sha256"] == "m"


def test_split_part_reread_stays_inside_its_part():
    seen = []
    def reread(f, pages): seen.append(sorted(pages)); return {}
    row = idrow(sha="m", uhid="", name="", pages=[pg(1, "", ""), pg(2, "", ""), pg(3, "", ""), pg(4, "", "")])
    run([("f", "b", row)], [dec("split", sha="m", split_at=3)], reread=reread)
    assert seen and all(max(p) <= 2 or min(p) >= 3 for p in seen)       # no call mixes the two parts' pages
    assert all(not (min(p) <= 2 < max(p)) for p in seen)


def test_human_decision_on_a_part_and_its_siblings():
    d = [dec("split", sha="m", split_at=3), dec("link", sha="m", individual_id="i7", part="p3-3")]
    recs = run([("f", "b", MIXED)], d)
    assert recs["f#p3-3"]["individual_id"] == "i7" and recs["f#p3-3"]["link_method"] == "human_review"
    assert recs["f#p1-2"]["individual_id"] == "i1" and "link_method" not in recs["f#p1-2"]


def test_no_overrides_changes_nothing():
    a = resolve([("f", "b", idrow())])[0]["f"]
    assert "link_method" not in a and a["rung"] == "R1"


def test_loader_skips_junk_and_orders_by_time(tmp_path):
    (tmp_path / "a.jsonl").write_text("not json\n" + json.dumps(dec("link", individual_id="i1", t="2026-12-12T12:00:00.000000Z")) + "\n" + json.dumps({"action": "link"}) + "\n")
    (tmp_path / "b.jsonl").write_text(json.dumps(dec("not_patient", individual_id="i1", t="2026-12-12T09:00:00.000000Z")) + "\n")
    ds = D.load_dir(str(tmp_path))
    assert [d["action"] for d in ds] == ["not_patient", "link"] and D.Overrides(ds).link("s")["individual_id"] == "i1"


def test_apply_human_on_combined_record():
    ov = D.Overrides([dec("link", individual_id="i3")])
    rec = {"file": "f", "status": "unresolved", "reasons": ["a_b_conflict"], "flags": [], "individual_id": None}
    out = AP.apply_human(rec, "s", ov, reg())
    assert out["status"] == "linked" and out["individual_id"] == "i3" and out["link_method"] == "human_review"


# ---- records ----
def build(rows, pages, decisions=(), **kw):
    r = reg(); ov = D.Overrides(decisions)
    recs, _ = L.Resolver(r, C.load(), overrides=ov).resolve([{"file": f, "batch": b, "row": row} for f, b, row in rows])
    files = [{"file": f, "sha256": row["sha256"], "batch": b, "rel": f"EHRC/{b}/{f}"} for f, b, row in rows]
    idrows = {row["sha256"]: row for _, _, row in rows}
    return R.build_records(recs, files, pages, idrows, r, "EHRC", "B1", C.load(), overrides=ov, now="2026-12-12T00:00:00Z", **kw)


def pgrow(sha, n, form="CONSENT_ANAESTHESIA", blank=False): return {"sha256": sha, "page": n, "form_code": form, "form_name": form.title(), "blank": blank}


def test_record_for_unlinked_file_has_reasons_pages_reads_and_candidates():
    row = idrow(sha="u1", name="Ramesh Kumar", uhid="UHID-100009")        # name matches i1, uhid does not exist
    recs = build([("u.pdf", "fold", row)], [pgrow("u1", 1), pgrow("u1", 2, "UNSURE")])
    assert len(recs) == 1
    r = recs[0]
    assert r["sha256"] == "u1" and r["hospital"] == "EHRC" and r["batch_id"] == "B1" and r["status"] == "unresolved"
    assert r["reasons"] and "form:UNSURE" in r["reasons"] and r["unsure_pages"] == [2]
    assert [p["page"] for p in r["pages"]] == [1, 2] and r["pages"][0]["image"] == "review/pages/u1/1.jpg" and r["pages"][0]["identity"]["patient_name"] == "Ramesh Kumar"
    assert r["source_folder"] == "EHRC/fold" and 0 < len(r["candidates"]) <= 5
    c = r["candidates"][0]
    assert {"individual_id", "uhid", "for", "against", "admissions", "score"} <= set(c)
    assert r["primary_reason"] in r["reasons"]


def test_linked_file_with_sure_forms_is_not_queued_but_unsure_page_queues_it():
    row = idrow(sha="l1")
    assert build([("l.pdf", "b", row)], [pgrow("l1", 1)]) == []
    recs = build([("l.pdf", "b", row)], [pgrow("l1", 1), pgrow("l1", 2, "UNSURE")])
    assert len(recs) == 1 and recs[0]["status"] == "linked" and recs[0]["reasons"] == ["form:UNSURE"]
    assert build([("l.pdf", "b", row)], [pgrow("l1", 1), pgrow("l1", 2, "UNSURE", blank=True)]) == []      # a blank page is not an unsure form


def test_at_most_five_candidates_and_dob_mobile_enrich():
    rows = registry_rows() + [{"individual_id": f"x{i}", "kx_uhid": f"UHID-9000{i}", "old_kx_uhids": "", "name": "Ramesh Kumar", "gender": "M", "age": "45", "hospital_uid": RC} for i in range(8)]
    r = Registry(rows, visit_rows())
    row = idrow(sha="c1", uhid="", name="Ramesh Kumar")
    recs, _ = L.Resolver(r, C.load()).resolve([{"file": "c", "batch": "b", "row": row}])
    out = R.build_records(recs, [{"file": "c", "sha256": "c1"}], [pgrow("c1", 1)], {"c1": row}, r, "EHRC", "B1", C.load(),
                          dobmob={"UHID-100001": {"dob": "1981-03-02", "mobiles": "{+910000000000}"}}, uidmap={"UHID-100001": {"individual_uid": "IU1", "account_uid": "AU1"}})
    cs = out[0]["candidates"]
    assert len(cs) == 5
    i1 = next((c for c in cs if c["individual_id"] == "i1"), None)
    if i1: assert i1["dob"] == "1981-03-02" and i1["individual_uid"] == "IU1" and i1["account_uid"] == "AU1"


def test_settled_files_leave_the_queue_and_split_files_queue_per_part():
    row = idrow(sha="u1", name="Totally Different")
    assert len(build([("u.pdf", "b", row)], [pgrow("u1", 1)])) == 1
    assert build([("u.pdf", "b", row)], [pgrow("u1", 1)], [dec("link", sha="u1", individual_id="i1")]) == []
    assert build([("u.pdf", "b", row)], [pgrow("u1", 1)], [dec("outside", sha="u1")]) == []
    m = build([("m.pdf", "b", MIXED)], [pgrow("m", n) for n in (1, 2, 3)])
    assert [r["key"] for r in m] == ["m"] and m[0]["primary_reason"].endswith("mixed_identity")
    parts = build([("m.pdf", "b", MIXED)], [pgrow("m", n) for n in (1, 2, 3)], [dec("split", sha="m", split_at=3), dec("link", sha="m", part="p1-2", individual_id="i1")])
    assert [r["key"] for r in parts] == []                 # p1-2 settled by a human, p3-3 links by itself


def test_rejected_candidate_is_not_offered_again():
    row = idrow(sha="u1", name="Ramesh Kumar", uhid="UHID-100009")
    first = build([("u.pdf", "b", row)], [pgrow("u1", 1)])[0]["candidates"]
    assert any(c["individual_id"] == "i1" for c in first)
    again = build([("u.pdf", "b", row)], [pgrow("u1", 1)], [dec("not_patient", sha="u1", individual_id="i1")])[0]["candidates"]
    assert all(c["individual_id"] != "i1" for c in again)


def test_write_all_and_index_csv(tmp_path):
    recs = build([("u.pdf", "fold", idrow(sha="u1", name="Totally Different"))], [pgrow("u1", 1)])
    sink = LocalSink(str(tmp_path)); R.write_all(sink, recs, "EHRC", "B1")
    assert json.load(open(tmp_path / "review/EHRC/u1.json"))["sha256"] == "u1"
    rows = list(csv.DictReader(open(tmp_path / "review/EHRC/index/B1.csv")))
    assert rows[0]["sha256"] == "u1" and rows[0]["batch_id"] == "B1" and rows[0]["record"] == "review/EHRC/u1.json" and rows[0]["primary_reason"]
    R.write_all(sink, recs, "EHRC", "B1")           # a re-run overwrites, never duplicates
    assert len(list(csv.DictReader(open(tmp_path / "review/EHRC/index/B1.csv")))) == 1


def test_training_examples_from_decisions():
    recs = build([("u.pdf", "b", idrow(sha="u1", name="Ramesh Kumar", uhid="UHID-100009"))], [pgrow("u1", 1)])
    ds = [dec("link", sha="u1", individual_id="i1"), dec("not_patient", sha="u1", individual_id="i5"), dec("form", sha="u1", page=1, form_code="DISCHARGE_SUMMARY"), dec("outside", sha="u1")]
    ex = D.training_examples(ds, {"u1": recs[0]})
    assert [e["task"] for e in ex] == ["patient_link", "patient_link", "page_form", "outside_record"]
    assert ex[0]["label"] == "same" and ex[1]["label"] == "different" and ex[2]["label"] == "DISCHARGE_SUMMARY" and all(e["label_source"] == "human_review" for e in ex)
