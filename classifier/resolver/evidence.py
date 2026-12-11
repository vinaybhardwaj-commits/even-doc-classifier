"""Turn one identity row (identity.extract output: file fields + pages[]) into resolver evidence."""
from collections import Counter
from ..identity import normalize as N
from . import uhid as U, names as NM

FIELDS = ("uhid", "ip_number", "patient_name", "age_sex", "hospital", "document_date")


def build(row):
    pages = row.get("pages") or [{"page": 1, **{k: row.get(k, "") for k in FIELDS}}]
    uhids, raws, ips, dates, hosp = Counter(), [], set(), set(), []
    for p in pages:
        raw = str(p.get("uhid") or "").strip()
        if raw:
            raws.append(raw)
            n = N.normalize_uhid(raw)
            if n: uhids[n] += 1
    hu, hl = N.normalize_hospital(row.get("hospital") or next((p.get("hospital") for p in pages if p.get("hospital")), ""))
    for p in pages:
        h = N.normalize_hospital(p.get("hospital"))
        if h[0] or h[1]: hosp.append(h)
        ip = N.normalize_ip(p.get("ip_number"), hu or h[0])
        if ip: ips.add(ip)
        d = N.parse_date(p.get("document_date"))
        if d: dates.add(d)
    names = [p.get("patient_name") for p in pages if N.name_tokens(p.get("patient_name"))]
    name = row.get("patient_name") if N.name_tokens(row.get("patient_name")) else (names[0] if names else "")
    age, sex = None, None
    for p in [row] + pages:
        a, s = N.parse_age_sex(p.get("age_sex"))
        age = a if age is None else age; sex = sex or s
    return {"pages": pages, "uhid_raw": raws, "uhids": sorted(uhids), "ips": sorted(ips), "dates": sorted(dates),
            "name": name or "", "names": [str(n) for n in names], "age": age, "sex": sex,
            "hospital_uid": hu, "hospital_label": hl, "outside": bool(hl and not hu),
            "baby": any(NM.is_baby(n) for n in names) or NM.is_baby(row.get("patient_name")),
            "rel": any(N.has_relationship(n) for n in names) or N.has_relationship(row.get("patient_name"))}


def page_conflicts(pages, max_ops=2, reg=None):
    """0-based indexes of pages whose identity conflicts with the first values seen. Like identity.family.flag_pages
    but a UHID within OCR-confusion distance of the reference is the same UHID (a misread, not another patient)."""
    ref_u = ref_ip = ref_n = None
    bad = []
    for i, p in enumerate(pages or []):
        u, ip, n = N.normalize_uhid(p.get("uhid")), N.normalize_ip(p.get("ip_number")), p.get("patient_name")
        if i:
            c_u = u and ref_u and not U.equivalent(u, ref_u, max_ops)
            if u and ref_u and u != ref_u and reg is not None and u in reg.by_uhid and ref_u in reg.by_uhid:
                # both registered: same individual (old/new UHID) is fine, different patients are a conflict, never a misread
                c_u = not set(reg.by_uhid[u]) & set(reg.by_uhid[ref_u])
            c_n = (N.name_tokens(n) and N.name_tokens(ref_n) and not N.has_relationship(n) and not N.has_relationship(ref_n)
                   and (NM.similarity(n, ref_n) or 0) < 0.5)
            if c_u or (ip and ref_ip and ip != ref_ip) or c_n:
                bad.append(i); continue
        ref_u, ref_ip = ref_u or u, ref_ip or ip
        ref_n = ref_n if N.name_tokens(ref_n) else n
    return bad
