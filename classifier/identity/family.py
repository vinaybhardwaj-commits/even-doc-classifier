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
    """pages: identity dicts in page order. Each page is compared with the first value seen so far for each field
    (uhid, ip number, name), so a page-1 without a UHID still anchors on the first page that has one. A page conflicts
    when its UHID or IP differs or its name disagrees; fields a page lacks never conflict. Returns 0-based indexes."""
    ref_u = ref_ip = ref_n = None
    bad = []
    for i, p in enumerate(pages or []):
        u, ip, n = N.normalize_uhid(p.get("uhid")), N.normalize_ip(p.get("ip_number")), p.get("patient_name")
        if i and ((u and ref_u and u != ref_u) or (ip and ref_ip and ip != ref_ip)
                  or (N.name_tokens(n) and N.name_tokens(ref_n) and N.normalize_name(n) != N.normalize_name(ref_n) and not N.name_agrees(n, ref_n))):
            bad.append(i); continue
        ref_u, ref_ip = ref_u or u, ref_ip or ip
        ref_n = ref_n if N.name_tokens(ref_n) else n
    return bad
