"""Filing-record builder. Field names are the future Firestore record_scans fields: snake_case, stable."""
import collections, hashlib
from .vendor.classifier_v3 import NON


def consensus(values):
    """Majority value over non-null page values. Returns (value, conflict)."""
    c = collections.Counter(v for v in values if v)
    if not c:
        return None, False
    top = c.most_common()
    best = top[0][0] if len(top) == 1 or top[0][1] > top[1][1] else sorted(v for v, n in top if n == top[0][1])[0]
    return best, len(c) > 1


def build_record(batch, operator, site, sha, first, last, pages, cat, created_at):
    """pages: page dicts for this document with form_code, decided_by, uhid, ip_number, admission_date, discharge_date, is_blank."""
    flags = []
    blank = [p for p in pages if p.get("is_blank") or p.get("form_code") in NON]
    if blank:
        flags.append("blank_pages")
    content = [p for p in pages if p not in blank] or pages
    form, _ = consensus([p.get("form_code") for p in content])
    agree = sum(1 for p in content if p.get("form_code") == form)
    if content and agree / len(content) < 0.6:
        flags.append("low_agreement")
    if any(not p.get("form_code") for p in pages):
        flags.append("unclassified_pages")
    uhid, conflict = consensus([p.get("uhid") for p in pages])
    if conflict:
        flags.append("uhid_conflict")
    if not uhid:
        flags.append("no_uhid")
    adm, _ = consensus([p.get("admission_date") for p in pages])
    dis, _ = consensus([p.get("discharge_date") for p in pages])
    ip, _ = consensus([p.get("ip_number") for p in pages])
    by = {p.get("decided_by") for p in pages}
    decided = by.pop() if len(by) == 1 else "mixed"
    entry = cat.get(form or "", {})
    return {"doc_id": f"{sha}_p{first:03d}-{last:03d}", "sha256": sha, "source_batch": batch, "operator": operator, "site": site,
            "pages": [first, last], "page_count": last - first + 1, "form_code": form, "family": entry.get("family"),
            "lexicon_class": entry.get("pulse_class", "UNKNOWN"), "uhid": uhid, "ip_number": ip, "admission_date": adm,
            "discharge_date": dis, "admission_matched": False, "decided_by": decided, "flags": sorted(flags), "created_at": created_at}
