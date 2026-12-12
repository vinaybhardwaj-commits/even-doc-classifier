from classifier.review import records as R


def test_results_from_docs_use_the_resolvers_own_reasons():
    rows = [{"file": "f1", "sha256": "s", "status": "linked", "reasons": [], "doc": {"start": 1, "end": 2}},
            {"file": "f1", "sha256": "s", "status": "unresolved", "reasons": ["R1:no_uhid", "audit:other_registered_uhid"], "flags": ["x"], "doc": {"start": 3, "end": 4}},
            {"file": "f2", "sha256": "t", "status": "linked", "reasons": [], "doc": {"start": 1, "end": 1}}]
    out = {r["file"]: r for r in R.results_from_docs(rows)}
    assert out["f1"]["status"] == "unresolved" and out["f1"]["reasons"] == ["R1:no_uhid", "audit:other_registered_uhid"] and out["f2"]["status"] == "linked"
    assert out["f1#p1-2"]["status"] == "linked" and out["f1#p3-4"]["reasons"] == ["R1:no_uhid", "audit:other_registered_uhid"] and "f2#p1-1" not in out
    assert R.primary_reason(out["f1"]["reasons"]) == "audit:other_registered_uhid" and R.primary_reason(["R1:external_issuer"]) == "R1:external_issuer" and R.primary_reason([]) == "no_reason"


def test_blank_form_documents_become_review_records():
    rows = [{"file": "f1", "sha256": "s", "status": "linked", "reasons": [], "doc": {"start": 1, "end": 2}},
            {"file": "f1", "sha256": "s", "status": "linked", "reasons": [], "doc": {"start": 3, "end": 3}},
            {"file": "f2", "sha256": "t", "status": "linked", "reasons": [], "doc": {"start": 1, "end": 1}}]
    blank = [{"file": "f1", "sha256": "s", "start": 3, "end": 3}, {"file": "f2", "sha256": "t", "start": 1, "end": 1}, {"file": None, "sha256": "u", "start": 1, "end": 1}]
    out = {r["file"]: r for r in R.results_from_docs(rows, blank)}
    assert out["f1#p3-3"]["status"] == "unresolved" and out["f1#p3-3"]["reasons"] == ["blank_form"] and out["f1#p1-2"]["status"] == "linked"
    assert out["f2"]["status"] == "unresolved" and R.primary_reason(out["f2"]["reasons"]) == "blank_form"
    extra = [{"file": "f2", "sha256": "t", "start": 1, "end": 1, "reason": "folder_label_mismatch"}]
    assert R.results_from_docs(rows, extra)[-1]["reasons"] == ["folder_label_mismatch"] or {r["file"]: r for r in R.results_from_docs(rows, extra)}["f2"]["reasons"] == ["folder_label_mismatch"]
