"""Review records: one JSON per file the pipeline did not file automatically, plus a per-batch index CSV.
No patient data in git: records are written to the mirror bucket only (review/<hospital>/<sha256>.json)."""
import csv, datetime as dt, io, json
from ..identity import normalize as N
from ..resolver import evidence as E, score as S, config as C

N_CANDIDATES = 5
UNSURE = ("UNSURE", "UNKNOWN", "UNRESOLVED")
# first match wins: the most telling reason leads the list view
PRIORITY = ("blank_form", "folder_label_mismatch", "a_b_conflict", "ab_disagree", "no_uhid_name_and_age_disagree", "outside_page_other_person", "other_registered_uhid", "folder_only_name_disagrees", "b_link_refused_a_mixed_identity", "mixed_identity", "outside_record", "outside_document",
            "name_mismatch", "uhid_not_found", "uhid_not_in_registry", "uhid_unparseable", "different_uhid_on_page", "other_patient_ip", "age_mismatch",
            "date_outside_admissions", "external_issuer", "relationship_name", "admission_not_found", "admission_date_mismatch", "no_uhid", "no_anchor", "no_candidates", "low_score", "name_not_agreed")
INDEX_COLS = ["sha256", "key", "hospital", "batch_id", "primary_reason", "reasons", "n_pages", "source_folder", "file", "top_uhid", "top_score", "unsure_pages", "record"]


def is_unsure(code): return not code or any(u in str(code).upper() for u in UNSURE)


def primary_reason(reasons):
    for p in PRIORITY:
        for r in reasons:
            if p in r: return r
    return reasons[0] if reasons else "no_reason"


def results_from_docs(doc_rows, blank_forms=None):
    """Document-level resolver results (resolver.doclevel results_docs.jsonl) -> the file/part-level results build_records reads. A file is `linked` only when ALL its documents are;
    its reasons are the resolver's own reason codes of its unlinked documents (first document first, no duplicates). A split file also gets one entry per document under `<file>#p<start>-<end>`
    so a part's record carries that part's own reasons."""
    by = {}
    for r in doc_rows: by.setdefault(r.get("file"), []).append(r)
    out = []
    keep = ("rung", "score", "margin", "evidence", "patient_uhid", "paths", "a_individual", "b_refusal")
    for f, rs in by.items():
        bad = [r for r in rs if r.get("status") != "linked"]
        reasons = list(dict.fromkeys(x for r in bad for x in (r.get("reasons") or [])))
        first = bad[0] if bad else rs[0]
        out.append({"file": f, "sha256": rs[0].get("sha256"), "status": "unresolved" if bad else "linked", "reasons": reasons, "flags": sorted({x for r in rs for x in (r.get("flags") or [])}), **{k: first.get(k) for k in keep}})
        if len(rs) > 1:
            for r in rs:
                d = r.get("doc") or {}
                if d.get("start") and d.get("end"): out.append({**{k: r.get(k) for k in keep}, "file": f"{f}#p{d['start']}-{d['end']}", "sha256": r.get("sha256"), "status": r.get("status"), "reasons": list(r.get("reasons") or []), "flags": list(r.get("flags") or [])})
    for b in blank_forms or []:           # extra review items {file, sha256, start, end[, reason]}: documents of blank / struck-through pages only: never filed into a chart, always a review record with reason blank_form
        f = b.get("file")
        if not f: continue
        part = f"{f}#p{b['start']}-{b['end']}"
        hit = next((o for o in out if o["file"] == part), None) or (next((o for o in out if o["file"] == f), None) if len(by.get(f) or []) <= 1 else None)
        if hit is None: hit = {"file": part, "sha256": b.get("sha256"), "flags": []}; out.append(hit)
        hit.update(status="unresolved", reasons=[b.get("reason") or "blank_form"])
    return out


def page_key(sha, n): return f"review/pages/{sha}/{n}.jpg"
def record_key(hospital, key): return f"review/{hospital}/{key}.json"       # key = sha256 or sha256#p<a>-<b>
def index_key(hospital, batch_id): return f"review/{hospital}/index/{batch_id}.csv"


def _age_note(ev, ind):
    d = ev["dates"][-1] if ev["dates"] else None
    if not (ind.get("dob") and d and ev["age"] is not None): return None
    a = S.age_at(ind["dob"], d)
    return f"DOB {ind['dob']} gives age {a:.0f} at {d}, page says {ev['age']}", abs(a - ev["age"]) <= 2


def candidate_view(c, ev, reg, uidmap, dobmob):
    ind = reg.inds[c["individual_id"]]
    kx = ind["kx_uhid"]
    u, dm = uidmap.get(kx, {}), dobmob.get(kx, {})
    pro = [f"{p['feature']}: {p['note'] or 'match'} ({p['weight']:+g})" for p in c["parts"] if p["weight"] > 0]
    con = [f"{p['feature']}: {p['note'] or 'mismatch'} ({p['weight']:+g})" for p in c["parts"] if p["weight"] < 0] + [f"blocked: {b}" for b in c["blocks"]]
    an = _age_note(ev, {**ind, "dob": ind.get("dob") or N.parse_date(dm.get("dob"))})
    if an: (pro if an[1] else con).append("dob: " + an[0])
    visits = sorted([v for v in ind["visits"] if v["ip"]], key=lambda v: str(v["start"] or ""))[-6:]
    return {"individual_id": ind["individual_id"], "uhid": kx, "names": ind["names"][:3], "gender": ind["gender"], "age": ind.get("age_raw") or ind["age"],
            "dob": dm.get("dob") or (str(ind["dob"]) if ind.get("dob") else None), "mobiles": dm.get("mobiles"), "individual_uid": u.get("individual_uid"),
            "account_uid": u.get("account_uid"), "score": c["score"], "for": pro, "against": con,
            "admissions": [{"ip": v["ip"], "start": str(v["start"] or ""), "end": str(v["end"] or "")} for v in visits]}


def load_maps(uid_csv=None, dobmob_csv=None):
    """kx_uhid -> row, from ~/rcr/mrd_uid_map_*.csv and mrd_dob_mobile_*.csv (both keyed by kx_uhid)."""
    def rd(p):
        out = {}
        if p:
            for r in csv.DictReader(open(p, newline="")): out.setdefault(r["kx_uhid"].strip().upper(), r)
        return out
    return rd(uid_csv), rd(dobmob_csv)


def build_records(results, files, pages, idrows, reg, hospital, batch_id, cfg=None, uidmap=None, dobmob=None, overrides=None, now=None, only=None):
    """-> list of review records. A file is in the queue when the pipeline left it unlinked, or any of its pages has no sure form
    type. Files a human already settled (link / outside / split) are left out. only: optional set of sha256 to restrict to."""
    cfg, uidmap, dobmob = cfg or C.load_profile(), uidmap or {}, dobmob or {}
    now = now or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    res = {r["file"]: r for r in results}
    pg = {}
    for p in pages: pg.setdefault(p["sha256"], []).append(p)
    out, seen = [], set()
    for f in files:
        sha = f.get("sha256")
        if not sha or sha in seen or (only is not None and sha not in only): continue
        seen.add(sha)
        name = f.get("file") or f.get("rel") or f.get("src") or sha
        allp = sorted(pg.get(sha, []), key=lambda p: p["page"])
        idr = idrows.get(sha) or {"pages": []}
        cuts = overrides.splits(sha) if overrides else []
        from .decisions import part_ranges
        rng = part_ranges([q.get("page", 1) for q in idr.get("pages") or []], max([p["page"] for p in allp] + [0]), cuts)    # same call as the ladder's
        units = [(None, name, 1, None)] if not rng else [(f"p{a}-{b}", f"{name}#p{a}-{b}", a, b) for a, b in rng]
        for part, uname, lo, hi in units:
            key = sha if not part else f"{sha}#{part}"
            r = res.get(uname) or (next((x for x in res.values() if x.get("sha256") == sha and not part), None))
            if overrides and overrides.resolved(key): continue
            inr = lambda n: n >= lo and (hi is None or n <= hi)
            plist = [p for p in allp if inr(p["page"])]
            unsure = [p["page"] for p in plist if is_unsure(p.get("form_code")) and not p.get("blank")]
            linked = bool(r and r["status"] == "linked")
            if linked and not unsure: continue
            reasons = list(r.get("reasons") or []) if r and not linked else []
            if not r: reasons = ["no_resolver_result"]
            if unsure: reasons.append("form:UNSURE")
            ev = E.build({**idr, "pages": [q for q in idr.get("pages") or [] if inr(q.get("page", 1))]} if part else idr, cfg["unknown_issuer_is_even"])
            reads = {p.get("page", 1): p for p in (idr.get("pages") or []) if inr(p.get("page", 1))}
            if not idr.get("pages") and not part and any(idr.get(k) for k in E.FIELDS): reads = {1: {"page": 1, **{k: idr.get(k, "") for k in E.FIELDS}}}   # file-level read = page 1
            pages_out = []
            for p in plist:
                rd = reads.get(p["page"]) or {}
                pages_out.append({"page": p["page"], "form_code": p.get("form_code"), "form_name": p.get("form_name"), "family": p.get("family"), "blank": bool(p.get("blank")),
                                  "title": p.get("title") or p.get("title_text") or "", "decided_by": p.get("decided_by"), "image": page_key(sha, p["page"]),
                                  "identity": {k: rd.get(k, "") for k in E.FIELDS} if rd else None})
            known = {p["page"] for p in pages_out}
            for n, rd in sorted(reads.items()):         # pages the identity reader saw but the page-form table does not list
                if n not in known: pages_out.append({"page": n, "form_code": None, "form_name": None, "blank": False, "title": "", "image": page_key(sha, n), "identity": {k: rd.get(k, "") for k in E.FIELDS}})
            pages_out.sort(key=lambda p: p["page"])
            rej = overrides.rejected(key) if overrides else set()
            cands = [candidate_view(c, ev, reg, uidmap, dobmob) for c in S.rank(ev, reg, cfg) if c["individual_id"] not in rej][:N_CANDIDATES]
            rel = (f.get("rel") or name).replace("\\", "/")
            out.append({"schema": 1, "hospital": hospital, "sha256": sha, "part": part, "key": key, "batch_id": batch_id, "file": uname,
                        "source_folder": rel.rsplit("/", 1)[0] if "/" in rel else "", "created_at": now, "status": (r or {}).get("status", "unresolved"),
                        "reasons": reasons, "primary_reason": primary_reason(reasons), "flags": (r or {}).get("flags", []),
                        "resolver": {k: (r or {}).get(k) for k in ("rung", "score", "margin", "evidence", "patient_uhid", "paths", "a_individual", "b_refusal")},
                        "n_pages": max([p["page"] for p in pages_out] + [0]), "unsure_pages": unsure, "pages": pages_out,
                        "identity_reads": [{"page": p["page"], **p["identity"]} for p in pages_out if p.get("identity")], "candidates": cands})
    return out


def index_csv(recs):
    b = io.StringIO(); w = csv.DictWriter(b, INDEX_COLS); w.writeheader()
    for r in recs:
        top = (r["candidates"] or [{}])[0]
        w.writerow({"sha256": r["sha256"], "key": r["key"], "hospital": r["hospital"], "batch_id": r["batch_id"], "primary_reason": r["primary_reason"], "reasons": ";".join(r["reasons"]),
                    "n_pages": r["n_pages"], "source_folder": r["source_folder"], "file": r["file"], "top_uhid": top.get("uhid", ""), "top_score": top.get("score", ""),
                    "unsure_pages": ";".join(map(str, r["unsure_pages"])), "record": record_key(r["hospital"], r["key"])})
    return b.getvalue()


def write_all(sink, recs, hospital, batch_id):
    """Records are keyed by sha256: re-running a batch overwrites a record, never duplicates it."""
    for r in recs: sink.put(record_key(hospital, r["key"]), json.dumps(r, ensure_ascii=False, indent=1))
    sink.put(index_key(hospital, batch_id), index_csv(recs), "text/csv")
    return len(recs)


def render_pages(sink, sha, pdf_bytes, max_pages=60, dpi=100, maxdim=1400):
    """Upload page JPEGs review/pages/<sha>/<n>.jpg (1-based) from a PDF or an image. -> page count."""
    import pymupdf as fitz
    def jpg(pm):
        if max(pm.width, pm.height) > maxdim:
            f = maxdim / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width * f), int(pm.height * f), None)
        if pm.alpha or pm.n > 3: pm = fitz.Pixmap(fitz.csRGB, pm)
        return pm.tobytes("jpeg", jpg_quality=75)
    try:
        d = fitz.open(stream=pdf_bytes, filetype="pdf"); n = 0
        for i in range(min(max_pages, d.page_count)):
            sink.put(page_key(sha, i + 1), jpg(d[i].get_pixmap(dpi=dpi)), "image/jpeg"); n += 1
        return n
    except Exception:
        sink.put(page_key(sha, 1), jpg(fitz.Pixmap(pdf_bytes)), "image/jpeg"); return 1
