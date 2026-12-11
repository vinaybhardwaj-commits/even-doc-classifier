"""EHBR: the pipeline resolve stage runs the ehbr profile and PATH B next to the ladder. Synthetic data only."""
import csv, os
from classifier.run import resolve_stage, cli as RC
from classifier.run.config import Ctx, read_jsonl, write_jsonl_atomic
from tests.resolver.helpers import idrow

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BR = "F8jrPHlVTWsvNtB1Iz0k"
HOSP = "Altius Hospitals, HBR Layout, Bengaluru"


def test_ehbr_default_profile_and_path_b(tmp_path):
    a = RC.build_parser().parse_args(["--source", "x", "--hospital", "EHBR", "--out", str(tmp_path)])
    assert RC.build_ctx(a).resolver_profile == "ehbr"
    a = RC.build_parser().parse_args(["--source", "x", "--hospital", "EHRC", "--out", str(tmp_path)])
    assert RC.build_ctx(a).resolver_profile == "batch"
    reg = tmp_path / "reg.csv"
    with open(reg, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["individual_id", "kx_uhid", "old_kx_uhids", "name", "alt_names", "gender", "age", "dob", "hospital_uid"]); w.writeheader()
        w.writerow({"individual_id": "p1", "kx_uhid": "AH2122/000417", "old_kx_uhids": "[]", "name": "Meena Sample", "alt_names": "[]", "gender": "F", "age": "", "dob": "1980-06-15", "hospital_uid": BR})
    c = Ctx(out=str(tmp_path / "out"), hospital="EHBR", registry=str(reg), resolver_path=REPO, resolver_profile="ehbr", log=lambda *a: None)
    files, ids = [], []
    for i, name in enumerate(["Meena Sample", ""]):
        r = idrow("" if i else "", name, "41/F" if name else "", hospital=HOSP, date="2022-02-10" if name else "", sha=f"{i:02x}" * 32)
        files.append({"file": f"AH2122-000417/9{i}/f{i}.pdf", "sha256": r["sha256"], "batch": f"AH2122-000417/9{i}", "rel": f"AH2122-000417/9{i}/f{i}.pdf"}); ids.append(r)
    write_jsonl_atomic(c.files_jsonl, files); write_jsonl_atomic(c.identity_jsonl, ids)
    write_jsonl_atomic(c.pages_jsonl, [{"id": f["sha256"] + "_0", "sha256": f["sha256"], "page": 0, "form_code": "LAB", "decided_by": "t", "vendor": "v1"} for f in files])
    info = resolve_stage.run(c)
    assert info["profile"]["name"] == "ehbr"
    b = {r["file"]: r for r in read_jsonl(c.p("resolve", "pathB", "results_b.jsonl"))}
    assert b[files[0]["file"]]["status"] == "linked" and b[files[0]["file"]]["individual_id"] == "p1"     # top folder = the AH number
    assert os.path.exists(c.p("resolve", "pathB", "results_ab.jsonl")) and info["path_b"]["files"] == 2
