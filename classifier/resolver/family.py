"""Folder family: a file with no usable page-level link joins the ONE patient that the other files of its folder link to
from their own pages, only if nothing in the file contradicts it. Folders with more than one page-linked patient never
link this way. A wrong link is worse than none, so every contradiction ends unlinked with a reason.

Contradictions (all fail closed):
  different_uhid_on_page  an Even-printed UHID that is not the folder patient's, unless it is an OCR misread of it
                          (table-confusable, <=2 edits) and the page name is not the other registered person's name
  different_name_on_page  a non-relative page name sharing no token (within one edit) with the folder patient
  date_outside_admissions a document date more than +-family_date_slack_days from every visit of the patient AND from
                          the dates of the folder's own linked files
Outside-hospital documents never join by folder (they need R4+R5 with name, age, sex and date). A folder also counts as
mixed when ANY of its files prints a registered Even UHID of a different patient, even if that file did not link by itself.
Reads: row['reads'] (alternative reads of the same pages, e.g. earlier passes) if given, else the evidence pages."""
import re
from datetime import timedelta
from ..identity import normalize as N
from . import names as NM, uhid as U


def name_ok(a, b):
    """True when the two names share a token of >=3 letters within one edit (a 'no contradiction' test, not a match)."""
    ta = [t for t in N.name_tokens(a) if len(t) >= 3]
    tb = [t for t in N.name_tokens(b) if len(t) >= 3]
    return any(NM.lev(x, y) <= 1 for x in ta for y in tb)


def read_uhid(raw, reg):
    """Normalised UHID of a printed read; a misprint the normaliser rejects ('UHD-123456') falls back to its digit run when
    that run is a registered UHID, so an unparseable number of another patient is still seen."""
    u = N.normalize_uhid(raw)
    if u or not raw: return u
    m = re.search(r"(\d{5,})", str(raw))
    return ("UHID-" + m.group(1)) if m and ("UHID-" + m.group(1)) in reg.known_uhids else None


def other_patient_read(reads, own_uhids, reg):
    """True when a read prints a registered Even UHID of ANOTHER patient AND that read's name or IP number belongs to that
    patient (a bare registered UHID may be a misread). Used to keep R1/R2 from linking a file that holds two patients."""
    for r in reads:
        u = read_uhid(r.get("uhid"), reg)
        if not u or u in own_uhids or u not in reg.known_uhids or U.equivalent(u, next(iter(own_uhids), ""), 2) and not r.get("ip_number"): continue
        inds = [reg.inds[i] for i in reg.by_uhid[u]]
        n = r.get("patient_name") or ""
        ip = N.normalize_ip(r.get("ip_number"))
        if (n and not N.has_relationship(n) and any(name_ok(n, nm) for x in inds for nm in x["names"])) or (ip and any(v["ip"] == ip for x in inds for v in x["visits"])):
            return True
    return False


def check(f, folder_ind, reg, folder_dates, cfg):
    """-> contradiction reason or None. f: ladder file state; folder_ind: registry individual of the folder patient."""
    ev, row = f["ev"], f["row"]
    # every page AND every alternative read is checked (reads are earlier passes over the same pages)
    extra = list(row.get("reads") or [])
    reads = list(ev["pages"]) + extra
    U0 = folder_ind["kx_uhid"]
    bad = None
    for i, r in enumerate(reads):
        issuer = ev["page_issuer"].get(i) if i < len(ev["pages"]) else "even"
        ru = read_uhid(r.get("uhid"), reg) if issuer == "even" else None
        n = r.get("patient_name") or ""
        if ru and ru not in folder_ind["uhids"]:
            other = reg.by_uhid.get(ru) and any(name_ok(n, nm) for iid in reg.by_uhid[ru] for nm in reg.inds[iid]["names"])
            misread = U.equivalent(ru, U0, 2) and not other and (not n or N.has_relationship(n) or not N.name_tokens(n)
                                                                 or any(name_ok(n, nm) for nm in folder_ind["names"]))
            if not misread: bad = "different_uhid_on_page"
        if n and not N.has_relationship(n) and N.name_tokens(n) and folder_ind["names"] and not any(name_ok(n, nm) for nm in folder_ind["names"]):
            bad = bad or "different_name_on_page"
    # a mother is not her baby: an adult-named page never joins a baby record by shared parent-name tokens
    if any(NM.is_baby(nm) for nm in folder_ind["names"]):
        for r in reads:
            n = r.get("patient_name") or ""
            if N.name_tokens(n) and not NM.is_baby(n) and not N.has_relationship(n): bad = bad or "adult_page_vs_baby_folder"
    # an Even IP number of another patient's admission is a contradiction
    own = {v["ip"] for v in folder_ind["visits"] if v["ip"]}
    for ip in ev["ips"]:
        if ip not in own and reg.ip_any.get(ip) and folder_ind["individual_id"] not in reg.ip_any[ip]: bad = bad or "other_patient_ip"
    d = next((x for x in (N.parse_date(p.get("document_date")) for p in list(reads) + list(ev["pages"])) if x), None)   # first date read (earlier passes first)
    if d:
        W = timedelta(days=cfg["family_date_slack_days"])
        in_adm = any(v["start"] and v["start"] - W <= d <= (v["end"] or v["start"]) + W for v in folder_ind["visits"])
        in_fold = bool(folder_dates) and min(folder_dates) - W <= d <= max(folder_dates) + W
        if not in_adm and not in_fold: bad = bad or "date_outside_admissions"
    return bad


def named_uhids(ev, reg):
    """Registered Even UHIDs printed on a file's pages WITH a page name that belongs to that registered person: evidence that
    the folder holds another real patient. A bare registered UHID is not enough (an OCR misread lands on a registered UHID
    often in a dense registry); the per-file check handles misreads."""
    out = set()
    for i, p in enumerate(ev["pages"]):
        if ev["page_issuer"].get(i) != "even": continue
        u, n = N.normalize_uhid(p.get("uhid")), p.get("patient_name") or ""
        if not u or u not in reg.known_uhids or not n or N.has_relationship(n) or not N.name_tokens(n): continue
        if any(name_ok(n, nm) for iid in reg.by_uhid[u] for nm in reg.inds[iid]["names"]): out.add(u)
    return out
