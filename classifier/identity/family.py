"""Group decided files into document families (individual, admission); flag pages whose identity differs from page 1."""
from . import normalize as N


def build_families(files):
    """files: iterable of dicts {sha256, decision: Decision|dict}. Linked files group by (individual_id, encounter_id);
    admission 'unknown' files group by (individual_id, ''). Unlinked files are returned separately, never grouped."""
    fams, unlinked = {}, []
    for f in files:
        d = f["decision"]; d = d if isinstance(d, dict) else d.to_dict()
        if d["status"] != "linked":
            unlinked.append({"sha256": f["sha256"], "reason": d["reason"]}); continue
        fams.setdefault((d["individual_id"], d["encounter_id"]), []).append(f["sha256"])
    return ({k: sorted(v) for k, v in fams.items()}, unlinked)


def flag_pages(pages):
    """pages: list of identity dicts in page order (uhid, ip_number, patient_name). Returns indexes (0-based) of pages
    whose identity conflicts with page 1. A page conflicts when it has a UHID that differs, an IP number that differs,
    or a name that disagrees. Fields a page lacks never conflict."""
    if not pages: return []
    first, bad = pages[0], []
    u0, ip0 = N.normalize_uhid(first.get("uhid")), N.normalize_ip(first.get("ip_number"))
    for i, p in enumerate(pages[1:], 1):
        u, ip = N.normalize_uhid(p.get("uhid")), N.normalize_ip(p.get("ip_number"))
        if (u and u0 and u != u0) or (ip and ip0 and ip != ip0) or \
           (N.name_tokens(p.get("patient_name")) and N.name_tokens(first.get("patient_name"))
            and not N.name_agrees(p.get("patient_name"), first.get("patient_name"))):
            bad.append(i)
    return bad
