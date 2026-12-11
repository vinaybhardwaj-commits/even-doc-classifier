"""Synthetic fixtures only. No real names / UHIDs."""
from classifier.resolver.registry import Registry
from classifier.resolver import ladder as L, config as C

RC, BR = "vZmEPseTKP3vS3DrZzrv", "F8jrPHlVTWsvNtB1Iz0k"
HOSP = "Even Hospitals Race Course Road"


def registry_rows():
    r = lambda i, u, n, g, a, h=RC: {"individual_id": i, "kx_uhid": u, "old_kx_uhids": "", "name": n, "gender": g, "age": a, "hospital_uid": h}
    return [r("i1", "UHID-100001", "Ramesh Kumar", "M", "45"), r("i2", "UHID-200002", "Lakshmi Devi", "F", "60"),
            r("i3", "UHID-300003", "Priya Rao", "F", "28"), r("i4", "UHID-300003", "Baby of Priya Rao", "F", "1 month"),
            r("i5", "UHID-100081", "Suresh Gowda", "M", "50"), r("i6", "AH5002", "Sample Beta", "F", "33"),
            r("i7", "UHID-700007", "Anil Shetty", "M", "40")]


def visit_rows():
    v = lambda u, enc, typ, s, e="", h=RC: {"uhid": u, "encounter_id": enc, "hospital_uid": h, "visit_type": typ, "visit_date": s, "discharge_date": e}
    return [v("UHID-100001", "IP-1234", "IP", "2026-07-10", "2026-07-14"), v("UHID-100001", "OPD-9", "OPD", "2025-03-05"),
            v("UHID-200002", "IP-55", "IP", "2026-08-01", "2026-08-05"), v("UHID-300003", "IP-77", "IP", "2026-09-01", "2026-09-04"),
            v("UHID-700007", "IP-90", "IP", "2026-10-01", "2026-10-03"),
            v("UHID-100081", "IP-31", "IP", "2026-06-01", "2026-06-03")]


def reg(): return Registry(registry_rows(), visit_rows())


def idrow(uhid="UHID-100001", name="Ramesh Kumar", age_sex="45/M", hospital=HOSP, date="", ip="", sha="s", pages=None):
    p = {"page": 1, "uhid": uhid, "ip_number": ip, "patient_name": name, "age_sex": age_sex, "hospital": hospital, "document_date": date}
    return {"sha256": sha, **{k: p[k] for k in ("uhid", "ip_number", "patient_name", "age_sex", "hospital", "document_date")},
            "pages_read": len(pages or [p]), "pages": pages or [p]}


def resolve(rows, cfg=None, **hooks):
    """rows: list of (file, batch, idrow) -> dict file -> record"""
    res = L.Resolver(reg(), cfg or C.load(), **hooks)
    recs, card = res.resolve([{"file": f, "batch": b, "row": r} for f, b, r in rows])
    return {r["file"]: r for r in recs}, card
