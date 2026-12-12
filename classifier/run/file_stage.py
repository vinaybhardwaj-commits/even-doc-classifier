"""Stage `file`: turn every processed scan into a ready-to-apply Even filing package, staged under filing-staging/ so the final apply/copy is mechanical.
Built to docs/filing/EVEN-CONTRACT.md + even_scan_doc.schema.json (the ingest.go write set). Per DOCUMENT (a page range of one scanned file; same split as the read stage):
  linked + known Even uids  ->  filing-staging/<H>/gcs/members/<individualUid>/mrd_scans/<ip_or_noip>/<uid>.pdf     the split PDF at the app-data layout
                                filing-staging/<H>/firestore/A/<uid>.json    miscellaneous_documents doc   (set, overwrite entire document)
                                filing-staging/<H>/firestore/preview_only/B/<uid>.json  all_documents PREVIEW, audit only, NEVER applied (Even's trigger writes B from A)
                                filing-staging/<H>/firestore/C/<ip-event-id>.json  ip_event               (create if missing, else ArrayUnion misc_document_uids)
                                filing-staging/<H>/text/<uid>.text.json      transcription (staging only, once a page is read)
  linked, no Even uids in --filing-uid-map -> filing-staging/<H>/_unmapped/<kx_uhid>/<doc_id>.pdf + .json (our provenance), no Firestore docs
  not linked / held                         -> filing-staging/<H>/_unlinked/<doc_id>.pdf + .json,                         no Firestore docs
Per hospital: manifest.jsonl, summary.json, index.csv (MRD). Our provenance lives only in A.additional_metadata.mrd_scan (a JSON string) and in the _unlinked/_unmapped sidecars.
Reads only pipeline outputs; no model calls. A linked file carrying `mixed_pages` is held (unlinked). Idempotent: ids, paths and timestamps are a function of the inputs and the first run,
identical content is not rewritten, a document that moves has its old staged files deleted. Never writes or deletes outside `filing-staging/`."""
import collections, csv, datetime, hashlib, io, json, os, re, subprocess
from . import readers, filing_even as FE, cohort as CO
from .config import read_jsonl

BUCKET = "clinical-infra-mrd-drive-mirror"
ROOT = "filing-staging"
SCHEMA_VERSION = "mrd_scan_provenance/1"
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "docs", "filing", "mrd_scan_provenance.schema.json")
HOLD_FLAGS = {"mixed_pages"}                      # a linked file with one of these is filed as unlinked, with the reason
DATE_FIELDS = (("identity", "document_date"), ("fields", "report_date"), ("fields", "prescription_date"), ("fields", "note_date"), ("fields", "discharge_date"), ("fields", "admission_date"))
LOW_AGREEMENT = 0.6
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe(s, default="x"):
    return _SAFE.sub("-", str(s or "")).strip("-.") or default


def uhid_safe(u):
    return safe(str(u or "").replace("/", "-"))


def date8(d):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(d or ""))
    return "".join(m.groups()) if m else None


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- sinks (the only code that writes)
class LocalSink:
    """Directory sink for dry runs: keys are paths under `root` and must start with filing-staging/."""
    def __init__(self, root): self.root = root

    def _p(self, key):
        if not key.startswith(ROOT + "/") or ".." in key.split("/"): raise ValueError(f"refusing key outside {ROOT}/: {key!r}")
        return os.path.join(self.root, *key.split("/"))

    def get(self, key):
        try:
            with open(self._p(key), "rb") as f: return f.read()
        except OSError: return None

    def put(self, key, data):
        """-> True if written, False if identical content was already there."""
        if self.get(key) == data: return False
        p = self._p(key); os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "wb") as f: f.write(data)
        os.replace(tmp, p); return True

    def delete(self, key):
        try: os.remove(self._p(key)); return True
        except OSError: return False


class GcsSink:
    def __init__(self, bucket=BUCKET, client=None):
        if client is None:
            from google.cloud import storage
            client = storage.Client(project="clinical-infra")
        self.b = client.bucket(bucket)

    @staticmethod
    def _chk(key):
        if not key.startswith(ROOT + "/") or ".." in key.split("/"): raise ValueError(f"refusing key outside {ROOT}/: {key!r}")

    def get(self, key):
        self._chk(key); bl = self.b.blob(key)
        return bl.download_as_bytes() if bl.exists() else None

    def put(self, key, data):
        if self.get(key) == data: return False
        self.b.blob(key).upload_from_string(data); return True

    def delete(self, key):
        self._chk(key); bl = self.b.blob(key)
        if bl.exists(): bl.delete(); return True
        return False


def fetch_object(ctx, sha, row=None, gcs_client=None, allow_gcs=True):
    """Source bytes of a scanned file: local first (manifest path, objects_dir/<sha>[.ext]), then gs://<bucket>/objects/<sha> (read-only). None when unavailable."""
    cands = []
    o = (row or {}).get("object")
    if o and os.path.isabs(o): cands.append(o)
    d = getattr(ctx, "objects_dir", None)
    if d and os.path.isdir(d): cands += [os.path.join(d, sha)] + [os.path.join(d, f) for f in sorted(os.listdir(d)) if f.startswith(sha + ".")]
    for c in cands:
        if os.path.isfile(c):
            with open(c, "rb") as f: return f.read()
    if not allow_gcs: return None
    try:
        if gcs_client is None:
            from google.cloud import storage
            gcs_client = storage.Client(project="clinical-infra")
        bl = gcs_client.bucket(BUCKET).blob(f"objects/{sha}")
        return bl.download_as_bytes() if bl.exists() else None
    except Exception:
        return None


def _fitz():
    try:
        import pymupdf as m
    except ImportError:
        import fitz as m
    return m


def split_pdf(data, ranges):
    """data: PDF or image bytes; ranges: [(first0, last0)] 0-based inclusive -> ([pdf bytes or None when out of range], page_count)."""
    m = _fitz(); src = m.open(stream=data, filetype=None)
    try:
        if not src.is_pdf:
            conv = m.open("pdf", src.convert_to_pdf()); src.close(); src = conv
        n, out = src.page_count, []
        for a, b in ranges:
            if a < 0 or b >= n or a > b: out.append(None); continue
            d = m.open(); d.insert_pdf(src, from_page=a, to_page=b)
            try: out.append(d.tobytes(deflate=True, garbage=3, no_new_id=True))      # no random document /ID: same input -> same bytes, so a rerun rewrites nothing
            except TypeError: out.append(d.tobytes(deflate=True, garbage=3))
            d.close()
        return out, n
    finally:
        src.close()


# ---------------------------------------------------------------- inputs
class Inputs:
    def __init__(self, ctx):
        self.ctx = ctx
        self.pages = read_jsonl(ctx.pages_jsonl)
        self.files = {f["sha256"]: f for f in read_jsonl(ctx.files_jsonl)}
        self.ingest = {r["sha256"]: r for r in read_jsonl(ctx.ingest_manifest)}
        res = {}
        for r in read_jsonl(ctx.p("resolve", "results.jsonl")): res[r.get("file")] = r
        self.link = {}
        for sha, f in self.files.items():
            r = res.get(f.get("file")) or res.get(sha)
            if r: self.link[sha] = r
        self.visits_all = collections.defaultdict(list)    # every visits.csv row per key (the export repeats an encounter, sometimes with an empty discharge); `visits` keeps the last, as before
        # document-level results (resolver.doclevel) when the resolve stage wrote them: a document takes ITS OWN link, not the file's
        self.doc_files, self.doc_link = set(), {}
        for r in read_jsonl(ctx.p("resolve", "results_docs.jsonl")):
            sha, d = r.get("sha256"), r.get("doc") or {}
            if not sha: continue
            self.doc_files.add(sha); self.doc_link[(sha, d.get("start"))] = r      # start None: an unsplit file (one live document)
        self.visits = collections.defaultdict(dict)       # (uhid, encounter_id) -> row
        vp = ctx.p("resolve", "visits.csv")
        if os.path.exists(vp):
            with open(vp, newline="", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    k = (r.get("uhid", "").strip().upper(), (r.get("encounter_id") or "").strip()); self.visits[k] = r
                    self.visits_all[k].append(r)
        w = ctx.p("work")
        self.labels = {r["id"]: r for r in read_jsonl(os.path.join(w, "final_labels.jsonl")) if r.get("id")}
        self.titles = {r["id"]: r for r in read_jsonl(os.path.join(w, "titles.jsonl")) if r.get("id") and "error" not in r}
        self.reads, self.extracts = {}, {}
        for r in read_jsonl(ctx.read_out):
            if r.get("kind") == "read" and r.get("id"): self.reads[r["id"]] = r
            elif r.get("kind") == "extract" and r.get("doc_id"): self.extracts[r["doc_id"]] = r
        self.read_pending = {r.get("id") for r in read_jsonl(ctx.read_pending)}


_GIT = {}


def git_commit():
    if "c" not in _GIT:
        try: _GIT["c"] = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=os.path.dirname(os.path.abspath(__file__)), capture_output=True, text=True, timeout=10).stdout.strip() or None
        except Exception: _GIT["c"] = None
    return _GIT["c"]


def resolver_profile(ctx):
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "resolver", "weights.json"), "rb") as f: w = hashlib.sha256(f.read()).hexdigest()[:12]
    except OSError: w = None
    return {"name": "reviewed_defaults", "offline": bool(getattr(ctx, "resolver_offline", True)), "weights_sha12": w}


# ---------------------------------------------------------------- document building
def _val(rec, sec, key):
    v = ((rec or {}).get(sec) or {}).get(key)
    v = v.get("value") if isinstance(v, dict) else v
    return v if isinstance(v, str) and v.strip() else None


def doc_date_of(ext):
    for sec, key in DATE_FIELDS:
        d = _val(ext, sec, key)
        if d and date8(d): return d[:10]
    return None


def cer_tier(conf):
    """Proxy from read confidence (1 - share of [illegible] words); not a measured character error rate."""
    return None if conf is None else "high" if conf >= 0.95 else "medium" if conf >= 0.85 else "low"


def link_block(res):
    """-> (link dict, individual_id, kx_uhid). Anything short of a clean linked result is filed as unlinked with the reasons."""
    if not res: return {"status": "no_result", "rung": None, "path": None, "evidence": [], "flags": [], "reasons": ["no resolver result for this file"], "held": None}, None, None
    flags = sorted(set(res.get("flags") or []))
    held = next((f"held:{f}" for f in flags if f in HOLD_FLAGS), None)
    linked = res.get("status") == "linked" and res.get("patient_uhid") and res.get("individual_id")
    status = "linked" if linked and not held else ("held" if linked else (res.get("status") or "unresolved"))
    rung = res.get("rung")
    path = None if status != "linked" else ("A" if rung in ("R1", "R2") else "B")
    reasons = [str(x) for x in (res.get("reasons") or [])][:8] + ([held] if held else [])
    if res.get("status") == "linked" and not linked: reasons.append("linked_without_identifiers")
    link = {"status": status, "rung": rung, "path": path, "evidence": [str(x)[:160] for x in (res.get("evidence") or [])][:8], "flags": flags, "reasons": reasons, "held": held}
    if status != "linked": return link, None, None
    return link, str(res["individual_id"]), str(res["patient_uhid"])


def admission_block(res, kx_uhid, visits):
    if not kx_uhid: return {"encounter_id": None, "admission_date": None, "discharge_date": None, "match_by": "none", "key": "_no_admission"}
    enc, by = res.get("admission_ip"), res.get("admission_match_by") or "none"
    if by == "pre_kx_altius" and not enc: enc = "pre_kx_altius"
    v = visits.get((kx_uhid.upper(), str(enc or ""))) or {}
    ad = date8(v.get("visit_date")) and v["visit_date"][:10]
    dd = date8(v.get("discharge_date")) and v["discharge_date"][:10]
    return {"encounter_id": enc or None, "admission_date": ad or None, "discharge_date": dd or None, "match_by": by if enc else "none", "key": safe(enc) if enc else "_no_admission"}


def build_docs(inp):
    """-> [doc dict] for every document, in a deterministic order (sha, first page)."""
    pages = [p for p in inp.pages if p.get("sha256")]
    cls_of, label_of, docs, doc_of = readers.classify_pages(pages)
    out = []
    for did, ps in docs.items():
        ps = sorted(ps, key=lambda p: p["page"]); sha = ps[0]["sha256"]
        out.append({"rx_id": did, "sha256": sha, "first": ps[0]["page"], "last": ps[-1]["page"], "pages": ps, "cls_of": cls_of})
    out.sort(key=lambda d: (d["sha256"], d["first"]))
    return out


def form_block(d, inp):
    ps = [p for p in d["pages"] if not p.get("blank") and d["cls_of"][p["id"]] != "BLANK"] or d["pages"]      # blank / struck-through pages inside a document never name it
    codes = collections.Counter(p.get("form_code") for p in ps if p.get("form_code"))
    code = max(codes, key=lambda c: (codes[c], c == ps[0].get("form_code"))) if codes else None
    sel = [p for p in ps if p.get("form_code") == code] if code else ps
    dec = collections.Counter(p.get("decided_by") for p in sel if p.get("decided_by"))
    agr = [inp.labels[p["id"]]["agreement"] for p in sel if p["id"] in inp.labels and isinstance(inp.labels[p["id"]].get("agreement"), (int, float))]
    first = next((p for p in sel), {})
    low = (min(agr) < LOW_AGREEMENT) if agr else (not code or any(x in ("panel_fallback", "unresolved") for x in dec))
    return {"code": code, "name": first.get("form_name"), "lexicon_class": first.get("pulse_class"), "family": first.get("family"), "catalogue_version": first.get("catalogue_version"),
            "decided_by": dec.most_common(1)[0][0] if dec else None, "agreement": round(sum(agr) / len(agr), 3) if agr else None}, bool(low)


def quality_block(d, inp, low):
    need = [p["id"] for p in d["pages"] if readers.readable(d["cls_of"][p["id"]])]
    got = [inp.reads[i] for i in need if i in inp.reads]
    pending = len(got) < len(need)
    eng = sorted({(r.get("route_reason") or "")[9:] if str(r.get("route_reason")).startswith("external:") else (r.get("engine") or "") for r in got} - {""})
    confs = [r["confidence"] for r in got if isinstance(r.get("confidence"), (int, float))]
    c = round(min(confs), 3) if confs else None
    return {"reader": "+".join(eng) if eng else None, "cer_tier": cer_tier(c), "min_read_confidence": c, "low_agreement": low, "read_pending": pending,
            "pages_readable": len(need), "pages_read": len(got)}, got


def extracted_block(d, inp):
    e = inp.extracts.get(d["rx_id"])
    if not e: return None
    return {"cls": e.get("cls"), "engine": e.get("engine"), "confidence": e.get("confidence"), "identity": e.get("identity"), "fields": e.get("fields")}


def build_meta(d, inp, ctx, cat_label):
    """-> (provenance dict, read records). Provenance = everything we know that Even's schema has no field for; it ships inside A.additional_metadata."""
    sha = d["sha256"]; first1, last1 = d["first"] + 1, d["last"] + 1
    doc_id = f"{sha}:{first1}-{last1}"
    f, ing, res = inp.files.get(sha, {}), inp.ingest.get(sha, {}), inp.link.get(sha)
    if sha in inp.doc_files: res = inp.doc_link.get((sha, first1)) or inp.doc_link.get((sha, None))       # per-document link; a document with no record of its own is unlinked
    link, iid, kx = link_block(res)
    adm = admission_block(res or {}, kx, inp.visits)
    form, low = form_block(d, inp)
    qual, got = quality_block(d, inp, low)
    ext = extracted_block(d, inp)
    ddate = doc_date_of(ext) or (adm["admission_date"])
    pgs = [{"n": p["page"] + 1, "form": p.get("form_code"), "blank": bool(p.get("blank")), "title": (inp.titles.get(p["id"]) or {}).get("printed_title") or None} for p in d["pages"]]
    meta = {"schema_version": SCHEMA_VERSION, "doc_id": doc_id, "canonical_name": None, "staging_path": None, "hospital": ctx.hospital,
            "individual_id": iid, "kx_uhid": kx, "link": link, "admission": {k: v for k, v in adm.items() if k != "key"},
            "source": {"sha256": sha, "paths": list(f.get("paths") or ing.get("paths") or ([f["rel"]] if f.get("rel") else [])), "vendor": f.get("vendor") or ing.get("vendor") or None,
                       "batches": [b for b in (f.get("batches") or ing.get("batches") or []) if b], "first_page": first1, "last_page": last1},
            "form": {**form}, "pages": pgs, "doc_date": ddate, "extracted_fields": ext, "text_ref": None, "quality": qual,
            "duplicates": [], "created_at": None,
            "pipeline": {"git_commit": git_commit(), "catalogue_version": form.get("catalogue_version") or cat_label, "resolver_profile": resolver_profile(ctx)}}
    return meta, got


def add_names(metas):
    """Canonical name <HOSP>_<UHID-safe>_<date>_<FORM>_<seq>.pdf; seq counts documents sharing the same stem, in (sha, first page) order. Unlinked: UNLINKED_<doc_id8>."""
    seen = collections.Counter()
    for m in metas:
        who = uhid_safe(m["kx_uhid"]) if m["kx_uhid"] else "UNLINKED_" + m["source"]["sha256"][:8]
        stem = f"{m['hospital']}_{who}_{date8(m['doc_date']) or date8(m['admission']['admission_date']) or 'NODATE'}_{safe(m['form']['code'], 'UNLABELLED')}"
        seen[stem] += 1
        m["canonical_name"] = f"{stem}_{seen[stem]:02d}.pdf"




def jbytes(o): return (json.dumps(o, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")


def prov_validator():
    try:
        import jsonschema
    except ImportError as e:
        raise RuntimeError("file: the `jsonschema` package is required to validate the staged documents (pip install jsonschema)") from e
    with open(SCHEMA_PATH, encoding="utf-8") as f: sch = json.load(f)
    v = jsonschema.validators.validator_for(sch)(sch)
    return lambda m: [e.message[:200] for e in v.iter_errors(m)][:5]


def mark_duplicates(metas):
    """duplicates = the same file seen under other Drive paths (source.paths[1:]). Different files with equal content are not inferred."""
    for m in metas:
        m["duplicates"] = [{"sha256": m["source"]["sha256"], "path": p} for p in m["source"]["paths"][1:]]


def iso_now(): return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def go_ts(iso): return FE.go_time(datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc))


def attach_cohort(metas, inp, src, hospital_uid=None):
    """meta['cohort'] for every LINKED document, None otherwise (no known patient -> no KX / Even keys). Admission-level diagnoses / procedures are pooled over the documents of ONE
    known encounter only; a document without an encounter (or pre-KX) carries its own page fields and never borrows another document's."""
    merged = {k: CO.merge_visit(rs) for k, rs in inp.visits_all.items()}      # cohort only: linking and the admission block keep inp.visits
    vix = CO.visit_index(merged)
    terms, group = {}, collections.defaultdict(list)
    for m in metas:
        ext = m.get("extracted_fields") or {}; cls = ext.get("cls")
        t = (cls, CO.page_terms(CO._flat(ext), cls, "dx"), CO.page_terms(CO._flat(ext), cls, "proc"), m["form"]["code"] or "UNLABELLED")
        terms[m["doc_id"]] = t
        enc = m["admission"]["encounter_id"]
        if m["link"]["status"] == "linked" and m["kx_uhid"] and enc and enc != "pre_kx_altius": group[(m["kx_uhid"].upper(), enc)].append(t)
    cache = {}
    for m in metas:
        if m["link"]["status"] != "linked" or not m["kx_uhid"]: m["cohort"] = None; continue
        enc = m["admission"]["encounter_id"]; kx = m["kx_uhid"]
        key = (kx.upper(), enc) if enc and enc != "pre_kx_altius" else (kx.upper(), m["doc_id"])
        if key not in cache:
            cache[key] = CO.admission_cohort(kx, enc, merged.get((kx.upper(), str(enc or ""))), vix, src, group.get(key) or [terms[m["doc_id"]]], hospital_uid, m["doc_date"])
        t = terms[m["doc_id"]]
        m["cohort"] = CO.doc_cohort(cache[key], t[0], CO._flat(m.get("extracted_fields")), t[3])


def keys_for(H, status, prov, kx, obj=None, A=None, B=None):
    """-> (pdf key, [other keys]) for one document."""
    if status == "filed":
        return f"{H}/gcs/{obj}", [f"{H}/firestore/A/{A['uid']}.json", f"{H}/firestore/preview_only/B/{A['uid']}.json"]
    base = f"{H}/_unmapped/{safe(kx)}/{prov['doc_id']}" if status == "unmapped" else f"{H}/_unlinked/{prov['doc_id']}"
    return base + ".pdf", [base + ".json"]


# ---------------------------------------------------------------- run
def run(ctx, sink=None, fetch=None, validate=None):
    inp = Inputs(ctx)
    local_dir = getattr(ctx, "filing_dir", None)
    synth = bool(getattr(ctx, "filing_synthetic_uids", False))
    if synth and not local_dir: raise SystemExit("file: --filing-synthetic-uids is for a local dry run (--filing-dir) only; a GCS run needs a real --filing-uid-map")
    uids = FE.UidMap.load(getattr(ctx, "filing_uid_map", None), synthetic=synth)
    app_bucket, placeholder = FE.resolve_bucket(getattr(ctx, "filing_app_bucket", None), getattr(ctx, "filing_target", None), local_dir)      # before any read or write
    sink = sink or (LocalSink(local_dir) if local_dir else GcsSink())
    fetch = fetch or (lambda sha, row: fetch_object(ctx, sha, row, allow_gcs=not local_dir))     # a local (dry-run) sink never touches GCS, not even to read
    V = {} if validate is False else validate if validate is not None else {**FE.validators(), "prov": prov_validator()}
    docs = build_docs(inp)
    shas = sorted({d["sha256"] for d in docs})
    lim = getattr(ctx, "filing_limit", None)
    if lim:
        if local_dir: shas = [s for s in shas if fetch_probe(ctx, s, inp.ingest.get(s))]     # dry run: the first N files whose object is on local disk
        shas = shas[:lim]
    keep = set(shas); docs = [d for d in docs if d["sha256"] in keep]
    cat_label = next((p.get("catalogue_version") for p in inp.pages if p.get("catalogue_version")), None)
    H = f"{ROOT}/{ctx.hospital}"
    prev_rows = {}
    for l in (sink.get(f"{H}/manifest.jsonl") or b"").decode("utf-8", "replace").splitlines():
        try: r = json.loads(l); prev_rows[r["doc_id"]] = r
        except (ValueError, KeyError): pass
    info = collections.Counter(written=0, unchanged=0, moved=0, removed_stale=0); rows, skipped = {}, collections.Counter()
    touched_c = set()

    def drop(row):
        for k in row.get("files") or []: sink.delete(k)
        if (row.get("event") or {}).get("c_key"): touched_c.add(row["event"]["c_key"])

    built = [(d, *build_meta(d, inp, ctx, cat_label)) for d in docs]
    add_names([b[1] for b in built]); mark_duplicates([b[1] for b in built])
    attach_cohort([b[1] for b in built], inp, CO.Sources(getattr(ctx, "cohort_dir", None)), ctx.uid)
    by_sha = collections.defaultdict(list)
    for b in built:
        if all(b[0]["cls_of"][p["id"]] == "BLANK" for p in b[0]["pages"]): skipped["blank_only"] += 1; continue      # a standalone blank/struck-through document is not a patient record
        by_sha[b[0]["sha256"]].append(b)
    for sha in shas:
        group = by_sha[sha]
        cur = {m["doc_id"] for _, m, _ in group}
        for did, p in list(prev_rows.items()):       # the file was re-segmented / a document became blank: what it no longer has is removed, never left beside the new ones
            if p.get("sha256") == sha and did not in cur: drop(p); prev_rows.pop(did); info["removed_stale"] += 1
        if not group: continue
        data = fetch(sha, inp.ingest.get(sha))
        if data is None: skipped["object_missing"] += len(group); continue
        try: pdfs, npages = split_pdf(data, [(d["first"], d["last"]) for d, *_ in group])
        except Exception as e: skipped["unreadable_object"] += len(group); ctx.log(f"file: {sha[:12]} unreadable ({type(e).__name__})"); continue
        for (d, prov, got), pdf in zip(group, pdfs):
            if pdf is None: skipped["range_beyond_file"] += 1; continue
            old = prev_rows.get(prov["doc_id"])
            iso = (old or {}).get("created_at") or iso_now(); ts = go_ts(iso)      # the first-run timestamp is kept, so a rerun is byte-identical
            prov["created_at"] = iso
            kx = prov["kx_uhid"]; ids, why = uids.resolve(kx, prov["individual_id"]) if prov["link"]["status"] == "linked" else (None, None)
            if why and why not in ("ok", "synthetic"): info["unmapped_" + why] += 1
            if ids: prov["even_ids"] = ids["choice"]; info["uid_choice_" + ids["choice"]["chosen_by"]] += 1; info["accounts_differ"] += ids["choice"]["accounts"] > 1
            status = "unlinked" if prov["link"]["status"] != "linked" else ("filed" if ids else "unmapped")
            A = B = ev = obj = None
            if status == "filed":
                vrow = inp.visits.get((kx.upper(), str(prov["admission"]["encounter_id"] or "")))
                ip_uid, has_ev, ad, dd = FE.ip_of(prov["admission"], vrow)
                A, B, ev, obj = FE.build(prov, ids, ip_uid, has_ev, ad, dd, pdf, ts, app_bucket, ctx.hospital)
            pdf_key, other = keys_for(H, status, prov, kx, obj, A, B)
            prov["staging_path"] = pdf_key
            tkey = f"{H}/text/{(A or {}).get('uid') or prov['doc_id']}.text.json" if got else None
            prov["text_ref"] = tkey
            if status == "filed":
                A["additional_metadata"][FE.PROV_KEY] = FE.provenance_string(prov)       # rebuilt now that staging_path / text_ref are known
            errs = (V["prov"](prov) if V.get("prov") else []) + (V["A"](A) + V["B"](B) if status == "filed" and V.get("A") else [])
            if errs: skipped["schema_invalid"] += 1; ctx.log(f"file: schema errors for {sha[:12]}: {errs[:2]}"); continue
            changed = sink.put(pdf_key, pdf)
            if status == "filed":
                changed |= sink.put(other[0], jbytes(FE.wrap_A(ids["account_uid"], ids["member_uid"], A)))
                changed |= sink.put(other[1], jbytes(FE.wrap_B_preview(B)))
            else:
                changed |= sink.put(other[0], jbytes(prov))
            files = [pdf_key] + other
            if got:
                tx = {"doc_id": prov["doc_id"], "pages": [{"n": int(r["id"].rsplit("_", 1)[-1]) + 1 if r["id"].rsplit("_", 1)[-1].isdigit() else None, "id": r["id"], "engine": r.get("engine"), "confidence": r.get("confidence"), "text": r.get("text")} for r in got]}
                changed |= sink.put(tkey, jbytes(tx)); files.append(tkey)
            if old:
                for k in set(old.get("files") or []) - set(files): sink.delete(k)           # moved (unlinked -> linked, new admission ...): the old staged copy goes
                if {k for k in old.get("files") or [] if not k.endswith(".text.json")} != {k for k in files if not k.endswith(".text.json")}: info["moved"] += 1
                oc = (old.get("event") or {}).get("c_key")
                if oc: touched_c.add(oc)
            event = None
            if ev:
                event = {**ev, "c_key": f"{H}/firestore/C/{ev['c_id']}.json"}; touched_c.add(event["c_key"])
            info["written" if changed else "unchanged"] += 1
            rows[prov["doc_id"]] = manifest_row(prov, status, A, B, ids, files, event, obj)
    merged = {**prev_rows, **rows}
    ordered = [merged[k] for k in sorted(merged)]
    nev = write_events(sink, H, ordered, touched_c, V, info, skipped)
    sink.put(f"{H}/manifest.jsonl", "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in ordered).encode("utf-8"))
    summ = summarize(ordered, ctx, skipped, info)
    sink.put(f"{H}/summary.json", jbytes(summ))
    sink.put(f"{H}/index.csv", index_csv(ordered))
    sink.put(f"{H}/cohort_index.csv", CO.index_csv(ordered))
    sink.put(f"{H}/cohort_coverage.json", jbytes(CO.coverage(ordered, CO.Sources(getattr(ctx, "cohort_dir", None)))))
    out = {"documents": len(rows), "manifest_rows": len(ordered), "files": len(shas), **dict(info), "events": nev, "by_status": dict(collections.Counter(r["status"] for r in rows.values())),
           "skipped": dict(skipped), "linked_pct": summ["linked_pct"], "sink": "local:" + local_dir if local_dir else "gcs:" + BUCKET, "synthetic_uids": synth, "app_bucket": app_bucket, "upload_uri_placeholder": placeholder}
    ctx.log(f"file: {out}")
    return out


def write_events(sink, H, rows, touched, V, info, skipped):
    """One C file per ip_event, rebuilt from every manifest row of the event (create body + the uids to ArrayUnion). An event no document points to any more is deleted."""
    groups = collections.defaultdict(list)
    for r in rows:
        if (r.get("event") or {}).get("c_key"): groups[r["event"]["c_key"]].append(r)
    n = 0
    for ck in sorted(set(groups) | touched):
        rs = groups.get(ck)
        if not rs: sink.delete(ck); continue
        evs = sorted((r["event"] for r in rs), key=lambda e: e["misc_uid"])
        ds = []
        for r in rs:
            if r["event"]["is_ds"]:
                a = sink.get(r["files"][1])
                if a: ds.append(json.loads(a)["data"]["document"])
        old = sink.get(ck)
        try: created = json.loads(old)["data"]["created_at"] if old else FE.go_time()
        except (ValueError, KeyError): created = FE.go_time()
        body = FE.event_doc(evs, ds, created)
        errs = V["C"](body) if V.get("C") else []
        if errs: skipped["schema_invalid_event"] += 1; continue
        sink.put(ck, jbytes(FE.wrap_C(body))); n += 1
    return n


def fetch_probe(ctx, sha, row):
    """True when the object is available locally (no network)."""
    o = (row or {}).get("object")
    if o and os.path.isabs(o) and os.path.isfile(o): return True
    d = getattr(ctx, "objects_dir", None)
    return bool(d and os.path.isdir(d) and (os.path.isfile(os.path.join(d, sha)) or any(f.startswith(sha + ".") for f in os.listdir(d))))


def manifest_row(m, status, A, B, ids, files, event, obj):
    return {"doc_id": m["doc_id"], "hospital": m["hospital"], "status": status, "sha256": m["source"]["sha256"], "first_page": m["source"]["first_page"], "last_page": m["source"]["last_page"],
            "page_count": len(m["pages"]), "files": files, "staging_path": m["staging_path"], "text_ref": m["text_ref"], "canonical_name": m["canonical_name"], "created_at": m["created_at"],
            "uid": (A or {}).get("uid"), "upload_uri": ((A or {}).get("document") or {}).get("upload_uri"), "individual_uid": (ids or {}).get("individual_uid") if A else None, "object": obj, "ip_uid": (A or {}).get("document", {}).get("ip_uid"),
            "event": event, "individual_id": m["individual_id"], "kx_uhid": m["kx_uhid"], "link_status": m["link"]["status"], "link_rung": m["link"]["rung"], "link_path": m["link"]["path"],
            "admission_match_by": m["admission"]["match_by"], "admission": {"encounter_id": m["admission"]["encounter_id"]}, "cohort": m.get("cohort"), "form_code": m["form"]["code"], "form_name": m["form"]["name"],
            "medical_document_type": ((B or {}).get("document_types") or [None])[0], "doc_date": m["doc_date"], "read_pending": m["quality"]["read_pending"],
            "pages_readable": m["quality"]["pages_readable"], "pages_read": m["quality"]["pages_read"], "low_agreement": m["quality"]["low_agreement"], "source_paths": m["source"]["paths"]}


def _pct(a, b): return round(100.0 * a / b, 1) if b else 0.0


def summarize(rows, ctx, skipped, info):
    n = len(rows); lk = sum(r["link_status"] == "linked" for r in rows)
    readable = [r for r in rows if r["pages_readable"]]
    return {"hospital": ctx.hospital, "documents": n, "files": len({r["sha256"] for r in rows}), "pages": sum(r["page_count"] for r in rows),
            "linked": lk, "linked_pct": _pct(lk, n), "by_status": dict(collections.Counter(r["status"] for r in rows)), "by_link_status": dict(collections.Counter(r["link_status"] for r in rows)),
            "by_form": dict(collections.Counter(r["form_code"] or "UNLABELLED" for r in rows).most_common()),
            "by_medical_document_type": dict(collections.Counter(r["medical_document_type"] for r in rows if r["medical_document_type"]).most_common()),
            "by_admission_match": dict(collections.Counter(r["admission_match_by"] for r in rows if r["link_status"] == "linked")),
            "with_ip_event": sum(bool(r.get("event")) for r in rows), "ip_events": len({r["event"]["c_key"] for r in rows if r.get("event")}),
            "read_coverage": {"documents_with_readable_pages": len(readable), "fully_read": sum(not r["read_pending"] for r in readable), "read_pending": sum(bool(r["read_pending"]) for r in readable),
                              "pages_readable": sum(r["pages_readable"] for r in rows), "pages_read": sum(r["pages_read"] for r in rows),
                              "docs_with_no_readable_pages": n - len(readable)},
            "last_run": {"at": now(), "skipped": dict(skipped), "written": info.get("written", 0), "unchanged": info.get("unchanged", 0), "moved": info.get("moved", 0)}}


def index_csv(rows):
    cols = ["canonical_name", "hospital", "status", "kx_uhid", "ip_uid", "doc_date", "form_code", "form_name", "medical_document_type", "page_count", "link_status", "read_pending", "uid", "individual_uid", "staging_path", "source_paths"]
    buf = io.StringIO(newline=""); w = csv.writer(buf, lineterminator="\n"); w.writerow(cols)
    for r in sorted(rows, key=lambda r: (r["kx_uhid"] or "~", r.get("ip_uid") or "", r["doc_date"] or "~", r["canonical_name"] or "")):
        w.writerow([" | ".join(r[c]) if c == "source_paths" else r.get(c) if r.get(c) is not None else "" for c in cols])
    return buf.getvalue().encode("utf-8")
