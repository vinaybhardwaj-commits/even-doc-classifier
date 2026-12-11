"""R3 issuer re-read (Sonnet). One call per file over its first pages: every patient number on each page with who issued it
(even | other_institution | unknown), plus the page's patient name / age-sex / date and whether the only name shown is a
relative or attender. The prompt is the one that produced the 11 Dec adjudication run (do not edit casually: caches key on it)."""
import re
from ..identity import normalize as N
from . import models as MD
from .stagecache import StageCache

SYS_ISSUER = ("You read scanned pages of Indian hospital records. For each page given (in order, 1-based), list every patient number printed or written on it "
 "(UHID, MRN, registration, OP, IP, case or file numbers, stickers, barcodes' printed digits). For each number give: number exactly as written; label as printed; "
 "issuer: even (printed by Even Hospital / Even Healthcare, e.g. UHID-######, AH../.. style), other_institution (another hospital, lab or clinic) or unknown; the issuing institution name; "
 "plus for the page: patient_name as written, age_sex as written, document_date (YYYY-MM-DD or empty), is_relative_or_attender_name (true when the only name shown is a relative, attender, guardian, 'B/O', 'W/O', 'S/O' or doctor). "
 "Reply with JSON only: {\"pages\":[{\"page\":1,\"numbers\":[{\"number\":\"\",\"label\":\"\",\"issuer\":\"even|other_institution|unknown\",\"institution\":\"\"}],"
 "\"patient_name\":\"\",\"age_sex\":\"\",\"document_date\":\"\",\"is_relative_or_attender_name\":false}]}. Copy exactly; leave empty when absent; do not guess.")

_IP_LABEL = re.compile(r"\b(IP|I\.P|IPD|IN-?PATIENT|ADM|ADMISSION|ER|EMERGENCY)\b", re.I)


def fields_of(page):
    """One issuer-read page -> evidence fields. Only an Even-issued number becomes uhid / ip_number; page issuer is 'even'
    when any number is Even-issued, 'other_institution' when numbers exist and none is Even, else left to the printed hospital."""
    nums = [n for n in (page.get("numbers") or []) if isinstance(n, dict) and str(n.get("number") or "").strip()]
    # a number labelled as someone else's (mother's MRN, attender's id) is never the patient's UHID / IP
    own = lambda n: not N.has_relationship(n.get("label"))
    even = [n for n in nums if n.get("issuer") == "even" and own(n)]
    out = {"page": page.get("page")}
    uh = [n for n in even if not _IP_LABEL.search(str(n.get("label") or ""))]
    ip = [n for n in even if _IP_LABEL.search(str(n.get("label") or ""))]
    if uh: out["uhid"] = str(uh[0]["number"]).strip()
    if ip: out["ip_number"] = str(ip[0]["number"]).strip()
    if even: out["issuer"] = "even"; out["hospital"] = str(even[0].get("institution") or "Even Hospital")
    elif nums and all(n.get("issuer") == "other_institution" for n in nums):
        out["issuer"] = "other_institution"; out["hospital"] = str(nums[0].get("institution") or "")
    elif nums: out["issuer"] = "unknown"
    nm = str(page.get("patient_name") or "").strip()
    if nm: out["patient_name"] = ("C/O " + nm) if page.get("is_relative_or_attender_name") else nm
    if page.get("age_sex"): out["age_sex"] = str(page["age_sex"])
    if page.get("document_date"): out["document_date"] = str(page["document_date"])
    out["external_numbers"] = [str(n["number"]).strip() for n in nums if n not in even]
    return out


def make_issuer_reader(images, meter, cache=None, client=None, profile=MD.DEFAULT_PROFILE, model=MD.M_SONNET, max_pages=6, offline=False):
    """-> reread(file_ctx, pages) -> {page_no: fields}. `images(sha, n)` supplies JPEG bytes. offline=True answers from the
    cache only (replay), returning {} on a miss."""
    cache = cache if cache is not None else StageCache(None)
    holder = {"c": client}

    def reread(f, pages):
        sha = (f.get("row") or {}).get("sha256") or f.get("sha256") or f.get("file")
        j = cache.get(sha)
        if j is None:
            if offline: return {}
            imgs = images(sha, max_pages)
            if not imgs: return {}
            if holder["c"] is None: holder["c"] = MD.bedrock_client(profile)
            j = MD.call_bedrock(holder["c"], "son", model, SYS_ISSUER, imgs, f"These are {len(imgs)} pages of one file. JSON only.", meter)
            if not isinstance(j.get("pages"), list): raise ValueError("bad issuer reply")
            cache.put(sha, {"pages": j["pages"]})
        return {int(p.get("page") or i + 1): fields_of(p) for i, p in enumerate(j.get("pages") or [])}
    return reread
