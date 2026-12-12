"""Turn one identity row (identity.extract output: file fields + pages[]) into resolver evidence."""
import re
from collections import Counter
from ..identity import normalize as N
from . import uhid as U, names as NM

_AH_WELL_FORMED = re.compile(r"AH\d{4}/\d{6}")
FIELDS = ("uhid", "ip_number", "patient_name", "age_sex", "hospital", "document_date", "dob", "mobile")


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
    dobs, mobiles = set(), set()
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
        bd = N.parse_date(p.get("dob"))
        if bd and bd.year > 1900: dobs.add(bd)
        mb = N.parse_mobile(p.get("mobile"))
        if mb: mobiles.add(mb)
    names = [p.get("patient_name") for p in pages if N.name_tokens(p.get("patient_name"))]
    name = row.get("patient_name") if N.name_tokens(row.get("patient_name")) else (names[0] if names else "")
    age, sex = None, None
    for p in [row] + pages:
        a, s = N.parse_age_sex(p.get("age_sex"))
        age = a if age is None else age; sex = sex or s
    has_even = "even" in issuers.values()
    return {"pages": pages, "row_ident": {k: row.get(k, "") for k in FIELDS}, "uhid_raw": raws, "uhids": sorted(uhids), "ips": sorted(ips), "dates": sorted(dates), "dobs": sorted(dobs), "mobiles": sorted(mobiles),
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


def _lead_name(raw):
    """'Mrs. X Y W/O Mr. Z' -> 'Mrs. X Y' (the patient part before a relationship marker), '' when nothing precedes it."""
    m = N._REL.search(str(raw or ""))
    return str(raw)[:m.start()].strip() if m else str(raw or "")


def _relaxed_conflicts(pages, reg, issuers):
    """EHBR (Altius) profile. A differing IP/admission number is not a different patient (several admissions, misreads); a UHID that
    is unregistered, or registered without its owner's name beside it, is a misread. STILL a conflict:
      * two different registered people, each page printing that person's number WITH a name that matches them;
      * two page names that share nothing. A relationship name ('X W/O Y') takes part through its patient part (X): it never
        switches the clash check off for the rest of the file;
      * a well-formed AH number that is not the first AH number (nor an OCR misread of it) on a page whose name does not agree with
        the first page's name AND whose sex differs from the first page's (another person's number, not a misread).
    -> sorted 0-based page indexes in conflict."""
    ev = [(i, p) for i, p in enumerate(pages or []) if issuers is None or issuers.get(i) == "even"]
    def usable_name(p):
        n = p.get("patient_name")
        n = _lead_name(n) if N.has_relationship(n) else n
        return n if N.name_tokens(n) else None
    anchors, bad = {}, set()
    for i, p in ev:
        n, u = p.get("patient_name"), N.normalize_uhid(p.get("uhid"))
        if u and u in reg.by_uhid and N.name_tokens(n) and not N.has_relationship(n):
            own = {iid for iid in reg.by_uhid[u] if any(N.name_agrees(n, rn) for rn in reg.inds[iid]["names"])}
            if own: anchors[i] = own
    first = min(anchors, default=None)
    for i in sorted(anchors):
        if i != first and not (anchors[i] & anchors[first]): bad.add(i)
    ref_n = None
    for i, p in ev:
        n = usable_name(p)
        if n is None: continue
        if ref_n is None: ref_n = n; continue
        if (NM.similarity(n, ref_n) or 0) < 0.5: bad.add(i)
    # An outside-institution page is not exempt from the identity veto: its patient name shares no token with the file's name AND its
    # age differs by > 3 y (at the page dates) or its sex differs -> another person's report in this file.
    ref_age, ref_sex, ref_date = None, None, None
    for i, p in ev:
        a, sx = N.parse_age_sex(p.get("age_sex"))
        if ref_age is None and a is not None: ref_age, ref_date = a, N.parse_date(p.get("document_date"))
        ref_sex = ref_sex or sx
    if ref_n:
        for i, p in enumerate(pages or []):
            if issuers is None or issuers.get(i) == "even": continue
            n = p.get("patient_name")
            if not N.name_tokens(n) or N.has_relationship(n) or NM.share_token(n, [ref_n]): continue
            a, sx = N.parse_age_sex(p.get("age_sex"))
            d = N.parse_date(p.get("document_date"))
            gap = ((d - ref_date).days / 365.25) if (d and ref_date) else 0.0
            if (sx and ref_sex and sx != ref_sex) or (a is not None and ref_age is not None and abs((a - gap) - ref_age) > 3): bad.add(i)
    ref = next(((i, p) for i, p in ev if _AH_WELL_FORMED.fullmatch(N.normalize_uhid(p.get("uhid")) or "")), None)
    if ref:
        ru, rn, rsex = N.normalize_uhid(ref[1].get("uhid")), usable_name(ref[1]), N.parse_age_sex(ref[1].get("age_sex"))[1]
        for i, p in ev:
            u = N.normalize_uhid(p.get("uhid"))
            if i == ref[0] or not u or not _AH_WELL_FORMED.fullmatch(u) or u == ru or U.equivalent(u, ru, 2): continue
            n, sex = usable_name(p), N.parse_age_sex(p.get("age_sex"))[1]
            if rn and n and sex and rsex and sex != rsex and not N.name_agrees(n, rn): bad.add(i)
    return sorted(bad)
