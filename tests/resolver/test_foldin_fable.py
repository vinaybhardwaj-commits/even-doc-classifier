"""Fable ship-gate HOLD: three FAMILY wrong-patient paths. Synthetic data only."""
from classifier.resolver import config as C, ladder as L
from classifier.resolver.registry import Registry
from helpers import idrow, reg, registry_rows, visit_rows, RC

BCFG = C.load_batch()


def run(rows, registry=None, **hooks):
    recs, _ = L.Resolver(registry or reg(), BCFG, **hooks).resolve([{"file": f, "batch": b, "row": r} for f, b, r in rows])
    return {r["file"]: r for r in recs}


def test_probe1_family_never_files_under_folder_patient_against_a_positive_model_id():
    page = idrow(uhid="UHID-100081", name="", age_sex="", sha="b")        # X = registered 100081; 1 table edit from folder patient 100001
    same_x = lambda e, c, ctx=None: {"verdict": "same", "candidate": "UHID-100081", "reason": ""}
    unsure = lambda e, c, ctx=None: {"verdict": "cannot_tell", "candidate": "", "reason": ""}
    other = lambda e, c, ctx=None: {"verdict": "same", "candidate": "UHID-700007", "reason": ""}
    for adj, conf in ((same_x, unsure), (same_x, other)):
        r = run([("a", "F", idrow(sha="a")), ("b", "F", page)], adjudicate=adj, confirm=conf)["b"]
        assert r["rung"] != "FAMILY" and r["patient_uhid"] != "UHID-100001"
    # no cached answer (offline replay) is unknown, not permission
    nc = lambda e, c, ctx=None: {"verdict": "cannot_tell", "candidate": "", "reason": "no cached answer"}
    assert run([("a", "F", idrow(sha="a")), ("b", "F", page)], adjudicate=nc, confirm=nc)["b"]["rung"] != "FAMILY"


def test_probe2_mother_page_never_joins_baby_folder_patient():
    rows = [{"individual_id": "m", "kx_uhid": "UHID-410001", "old_kx_uhids": "", "name": "Meena Iyer", "gender": "F", "age": "30", "hospital_uid": RC},
            {"individual_id": "b", "kx_uhid": "UHID-410002", "old_kx_uhids": "", "name": "Baby of Meena Iyer", "gender": "F", "age": "1 month", "hospital_uid": RC}]
    R = Registry(rows, [])
    baby = idrow(uhid="UHID-410002", name="Baby of Meena Iyer", age_sex="", sha="a")
    mom = idrow(uhid="", name="Meena Iyer", age_sex="", sha="b")
    recs = run([("a", "F", baby), ("b", "F", mom)], registry=R)
    assert recs["a"]["patient_uhid"] == "UHID-410002"          # the folder patient is the baby
    assert recs["b"]["patient_uhid"] != "UHID-410002"


def test_probe3_other_patients_even_ip_blocks_family():
    page = idrow(uhid="", name="", age_sex="", ip="IP-55", date="", sha="b")      # IP-55 is Lakshmi Devi's admission
    r = run([("a", "F", idrow(sha="a")), ("b", "F", page)])["b"]
    assert r["patient_uhid"] != "UHID-100001" and r["rung"] != "FAMILY"


def test_family_checks_pages_and_reads_both():
    page = idrow(uhid="UHID-555555", name="", sha="b")
    page["reads"] = [{"uhid": "", "patient_name": ""}]
    assert run([("a", "F", idrow(sha="a")), ("b", "F", page)])["b"]["rung"] != "FAMILY"
