"""Single exclusion list for the MedGemma-MRD cycle: every blind / eval page (page id = <file sha>_<page>) and every FILE that holds one, with its sources.
Blind sets: EHRC blind 200, EHBR blind 200, key_ids (200), manifest blind (400), kn100 + holdout_kn files, OCR bake-off sample, docs-api / bench sample, any new-hospital blind sample (--extra), and the proposed clean EHBR blind v2.
Every training-set builder (build_r5/r6/r7, build_train, cycle.build_cls_set, cycle.harvest) loads this list and calls assert_clean(...) on what it selected: a hit raises LeakError (hard stop, no output written).
Build / refresh:  python -m cycle.exclusion build [--extra ids_or_shas.txt ...]   -> ~/rcr/medgemma/exclusion/exclusion_list.json (ids are file hashes, no PHI; not in git)
Check ids:        python -m cycle.exclusion check ids.txt"""
import hashlib, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RCR = os.path.expanduser("~/rcr"); DIR = "medgemma/exclusion"; NAME = "exclusion_list.json"
sha = lambda i: i.rsplit("_", 1)[0]
class LeakError(AssertionError): pass
def _J(p):
    for l in open(p, errors="ignore"):
        l = l.strip()
        if l.startswith("{"):
            try: yield json.loads(l)
            except Exception: pass
def _walk(o, out):
    if isinstance(o, str) and len(o) > 64 and o[64:65] == "_": out.add(o)
    elif isinstance(o, dict): [_walk(v, out) for v in o.values()]; [_walk(k, out) for k in o]
    elif isinstance(o, list): [_walk(v, out) for v in o]
def sources(rcr=RCR, extra=()):
    """-> {source name: (page ids, file shas)}; optional missing source files are skipped but recorded as absent; REQUIRED sources (ehrc_blind200, ehbr_blind200, ehbr_blind_v2) missing or empty raise LeakError"""
    S, ab = {}, []
    def src(name, pages=(), files=()): S[name] = (set(pages), set(files))
    p = f"{rcr}/medgemma/r4/blind_keys_r5.json"
    if os.path.exists(p):
        k = json.load(open(p)); src("ehrc_blind200", k.get("ehrc_key2", [])); src("ehbr_blind200", k.get("ehbr_key", []))
    else: ab.append(p)
    p = f"{rcr}/key_ids.txt"
    if os.path.exists(p): src("key_ids", open(p).read().split())
    else: ab.append(p)
    p = f"{rcr}/student/data/manifest.jsonl"
    if os.path.exists(p): src("manifest_blind", [d["key"] for d in _J(p) if d.get("blind")])
    else: ab.append(p)
    p = f"{rcr}/kn100/reference.json"
    if os.path.exists(p): src("kn100", json.load(open(p)))
    else: ab.append(p)
    p = f"{rcr}/medgemma/r4/holdout_kn.json"
    if os.path.exists(p): h = json.load(open(p)); src("holdout_kn", h.get("ids", []), h.get("files", []))
    else: ab.append(p)
    for name, fn in (("ocr_bakeoff200", "ocr_bakeoff/sample.json"), ("docsapi_bench", "bench/sample.json")):
        p = f"{rcr}/{fn}"
        if os.path.exists(p): s = set(); _walk(json.load(open(p)), s); src(name, s)
        else: ab.append(p)
    p = f"{rcr}/medgemma/exclusion/ehbr_blind_v2_pages.txt"
    if os.path.exists(p): src("ehbr_blind_v2", [x for x in open(p).read().split() if x])
    else: ab.append(p)
    for f in extra:      # one id (sha_page) or bare file sha per line; e.g. the 200-page blind sample of a new hospital
        ids = [l.strip() for l in open(f) if l.strip()]; src("extra:" + os.path.basename(f), [i for i in ids if "_" in i], [i for i in ids if "_" not in i])
    bad = [n for n in REQUIRED if not S.get(n) or not S[n][0]]
    if bad: raise LeakError(f"required exclusion source(s) missing or empty: {bad}; absent files: {ab}")      # fail closed: a blind key we cannot read must stop every builder
    return S, ab
REQUIRED = ("ehrc_blind200", "ehbr_blind200", "ehbr_blind_v2")
IMG_KEYS = ("image", "img", "image_path", "images", "path")
_HEX = re.compile(r"^[0-9a-f]{12,64}$"); _SYNTH = re.compile(r"^(syn|moz|mozc)\d")
def refs(x):
    """Normalise ANY page reference to its candidate FILE sha(s): a str id or a row dict. Handles `<sha64>_<NNNN>`, `<sha[:16]>_<n>` (batch runner pages.jsonl), bare full/short sha, `_pN`, `_plain`, `#x`, 0/1-based pages (file level, so the page index is irrelevant),
    upper-case, and the row fields sha256 / sha / file. -> (list of lower-case hex candidates, synthetic?). No candidate and not synthetic = unparseable (callers fail closed)."""
    row = x if isinstance(x, dict) else {"id": x}; c = []
    for k in ("sha256", "sha", "file"):
        v = row.get(k)
        if isinstance(v, str) and _HEX.match(v.strip().lower()): c.append(v.strip().lower())
    i = str(row.get("id") or row.get("page_id") or "").strip().lower().split("#")[0]
    if i:
        t = i.split("_")[0]
        if _HEX.match(t): c.append(t)
    for k in IMG_KEYS:      # an image path can name a different page than the id (clean id, blind crop): its file sha counts too
        for v in (row.get(k) if isinstance(row.get(k), list) else [row.get(k)]):
            if not isinstance(v, str) or not v.strip(): continue
            b = os.path.splitext(v.strip().replace("\\", "/").rsplit("/", 1)[-1])[0].lower().split("#")[0]
            for t in re.split(r"[_\-. ]", b)[:1]:
                if _HEX.match(t): c.append(t)
            for t in re.findall(r"[0-9a-f]{64}", v.lower()): c.append(t)       # any full sha in the path (directory names too)
    syn = bool(i) and bool(_SYNTH.match(i)) and not c
    return c, syn
class Excl:
    def __init__(self, pages, files, meta=None):
        self.pages, self.files, self.meta = set(pages), set(files), meta or {}; self._pre = None
    def _file_hit(self, h):
        if len(h) == 64: return h in self.files
        if self._pre is None: self._pre = {f[:12] for f in self.files}
        return h[:12] in self._pre and any(f.startswith(h) for f in self.files)     # short sha prefix: any excluded file sharing it
    def hit(self, i):
        """True = excluded OR not provably clean (unparseable reference: fail closed). Accepts an id string or a row dict."""
        c, syn = refs(i)
        if syn: return False
        if not c: return True
        sid = i if isinstance(i, str) else str(i.get("id") or "")
        if sid in self.pages or any(self._file_hit(h) for h in c): return True
        if isinstance(i, dict):
            for k in IMG_KEYS:
                for v in (i.get(k) if isinstance(i.get(k), list) else [i.get(k)]):
                    if isinstance(v, str) and os.path.splitext(v.rsplit("/", 1)[-1])[0] in self.pages: return True
        return False
    def hits(self, ids): return sorted((i if isinstance(i, str) else str(i.get("id"))) for i in ids if self.hit(i))
    def to_json(self): return dict(pages=sorted(self.pages), files=sorted(self.files))
    @classmethod
    def from_json(cls, d): return cls(d["pages"], d["files"])
def build(rcr=RCR, extra=(), write=True):
    S, ab = sources(rcr, extra); pages = set().union(*[p for p, _ in S.values()]) if S else set(); files = {h for i in pages for h in refs(i)[0]}.union(*[f for _, f in S.values()]) if S else set()
    meta = dict(version=1, pages=len(pages), files=len(files), absent_sources=ab, by_source={k: dict(pages=len(p), files=len({h for i in p for h in refs(i)[0]} | f)) for k, (p, f) in S.items()})
    body = dict(meta=meta, pages=sorted(pages), files=sorted(files)); meta["sha256"] = hashlib.sha256(json.dumps([body["pages"], body["files"]]).encode()).hexdigest()
    if write:
        d = f"{rcr}/{DIR}"; os.makedirs(d, exist_ok=True); json.dump(body, open(f"{d}/{NAME}", "w"), indent=0)
    return Excl(pages, files, meta)
def load(rcr=RCR, refresh=False, extra=()):
    """always rebuilt from the sources (a few MB of json), so a builder can never run on a stale or absent list; the on-disk copy is refreshed unless extra files were given (those are per-call)"""
    return build(rcr, extra, write=not extra)
def assert_clean(ids, ex, what="training set"):
    """hard stop: no selected page may be a blind page or sit in a file that holds one. An empty list is itself an error (a missing list would pass everything)."""
    if not ex.pages: raise LeakError("exclusion list is empty: refusing to build " + what)
    bad = ex.hits(ids)
    if bad: raise LeakError(f"{len(bad)} excluded (blind/eval) pages reached the {what}, e.g. {bad[:3]}")
    return len(ex.pages), len(ex.files)
def write_jsonl(path, rows, ex, what="training set"):
    """THE ONLY way a train/val/eval-training jsonl is written: assert_clean on the final rows (whole rows, so sha256/file fields count), then write. Nothing is written when it raises."""
    rows = list(rows); assert_clean(rows, ex, what + " " + os.path.basename(path))
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True); tmp = path + ".tmp"
    with open(tmp, "w") as f:
        for r in rows: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, path); return len(rows)
if __name__ == "__main__":
    if sys.argv[1] == "build":
        ex = build(extra=[a for a in sys.argv[2:] if a != "--extra"]); print(json.dumps(ex.meta, indent=1))
    elif sys.argv[1] == "check":
        ex = load(); ids = [l.strip() for l in open(sys.argv[2]) if l.strip()]; h = ex.hits(ids); print(f"{len(h)} of {len(ids)} excluded"); sys.exit(1 if h else 0)
