"""Turn one identity row (identity.extract output: file fields + pages[]) into resolver evidence."""
from collections import Counter
from ..identity import normalize as N
from . import uhid as U, names as NM

FIELDS = ("uhid", "ip_number", "patient_name", "age_sex", "hospital", "document_date")


ISSUERS = ("even", "other_institution", "unknown")


def page_issuer(p):
    """-> 'even' | 'other_institution' | 'unknown'. An explicit page['issuer'] from the reader wins, but 'even' is only
    accepted when the printed hospital is not another institution (fail closed). Otherwise derived from the printed
    institution (identity.normalize.normalize_hospital)."""
    uid, label = N.normalize_hospital(p.get("hospital"))
    derived = "even" if uid else ("other_institution" if label else "unknown")
    given = str(p.get("issuer") or "").strip().lower()
    if given in ("outside", "other"): given = "other_institution"
    if given not in ISSUERS: return derived
    if given == "even" and derived == "other_institution": return "other_institution"
    return given


def build(row, unknown_issuer_is_even=False):
    """Only ids printed by Even count as UHID / IP evidence. Outside hospitals' and labs' own patient ids are kept as
    external_ids and never anchor or generate candidates. A page with no printed institution counts as Even only when
    another page of the file is Even (or unknown_issuer_is_even is set)."""
    pages = row.get("pages") or [{"page": 1, **{k: row.get(k, "") for k in FIELDS}}]
    issuers = {i: page_issuer(p) for i, p in enumerate(pages)}
    if "even" in issuers.values() or unknown_issuer_is_even:
        issuers = {i: ("even" if v == "unknown" else v) for i, v in issuers.items()}
    uhids, raws, ext, ips, dates = Counter(), [], [], set(), set()
    hu = next((N.normalize_hospital(p.get("hospital"))[0] for i, p in enumerate(pages) if issuers[i] == "even" and N.normalize_hospital(p.get("hospital"))[0]), "")
    hl = next((N.normalize_hospital(p.get("hospital"))[1] for p in pages if N.normalize_hospital(p.get("hospital"))[1]), "")
    for i, p in enumerate(pages):
        raw = str(p.get("uhid") or "").strip()
        ipraw = str(p.get("ip_number") or "").strip()
        if issuers[i] != "even":
            if raw: ext.append(raw)
            if ipraw: ext.append(ipraw)
        else:
            if raw:
                raws.append(raw)
                n = N.normalize_uhid(raw)
                if n: uhids[n] += 1
            ip = N.normalize_ip(p.get("ip_number"), hu)
            if ip: ips.add(ip)
        d = N.parse_date(p.get("document_date"))
        if d: dates.add(d)
    names = [p.get("patient_name") for p in pages if N.name_tokens(p.get("patient_name"))]
    name = row.get("patient_name") if N.name_tokens(row.get("patient_name")) else (names[0] if names else "")
    age, sex = None, None
    for p in [row] + pages:
        a, s = N.parse_age_sex(p.get("age_sex"))
        age = a if age is None else age; sex = sex or s
    has_even = "even" in issuers.values()
    return {"pages": pages, "uhid_raw": raws, "uhids": sorted(uhids), "ips": sorted(ips), "dates": sorted(dates),
            "external_ids": ext, "page_issuer": issuers, "has_even_page": has_even,
            "name": name or "", "names": [str(n) for n in names], "age": age, "sex": sex,
            "hospital_uid": hu, "hospital_label": hl, "outside": (not has_even) and "other_institution" in issuers.values(),
            "baby": any(NM.is_baby(n) for n in names) or NM.is_baby(row.get("patient_name")),
            "rel": any(N.has_relationship(n) for n in names) or N.has_relationship(row.get("patient_name"))}


def page_conflicts(pages, max_ops=2, reg=None, issuers=None, relaxed=False):
    """0-based indexes of pages whose identity conflicts with the first values seen. Like identity.family.flag_pages
    but a UHID within OCR-confusion distance of the reference is the same UHID (a misread, not another patient)."""
    if relaxed and reg is not None: return _relaxed_conflicts(pages, reg, issuers)
    ref_u = ref_ip = ref_n = None
    bad = []
    for i, p in enumerate(pages or []):
        u, ip, n = N.normalize_uhid(p.get("uhid")), N.normalize_ip(p.get("ip_number")), p.get("patient_name")
        if issuers is not None and issuers.get(i) != "even": u = ip = None       # an outside lab's own ids are not Even ids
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


def _relaxed_conflicts(pages, reg, issuers):
    """EHBR (Altius) profile. A differing IP/admission number is not a different patient (several admissions, misreads); a UHID that
    is unregistered, or registered but without its owner's name beside it, is a misread, not a conflict. STILL a conflict:
      * two different registered people, each page printing that person's number WITH a name that matches them;
      * two page names that share nothing (as before). Relationship names never count (as before).
    -> 0-based page indexes in conflict (pages after the first anchored person that name another anchored person, and name clashes)."""
    anchors, bad, ref_n = {}, [], None
    for i, p in enumerate(pages or []):
        if issuers is not None and issuers.get(i) != "even": continue
        n = p.get("patient_name")
        u = N.normalize_uhid(p.get("uhid"))
        own = set()
        if u and u in reg.by_uhid and N.name_tokens(n) and not N.has_relationship(n):
            own = {iid for iid in reg.by_uhid[u] if any(N.name_agrees(n, rn) for rn in reg.inds[iid]["names"])}
        if own: anchors[i] = own
    first = min(anchors, default=None)
    for i in sorted(anchors):
        if i != first and not (anchors[i] & anchors[first]): bad.append(i)
    for i, p in enumerate(pages or []):
        if issuers is not None and issuers.get(i) != "even": continue
        n = p.get("patient_name")
        if i and N.name_tokens(n) and N.name_tokens(ref_n) and not N.has_relationship(n) and not N.has_relationship(ref_n) \
                and (NM.similarity(n, ref_n) or 0) < 0.5 and i not in bad: bad.append(i)
        ref_n = ref_n if N.name_tokens(ref_n) else n
    return sorted(bad)
