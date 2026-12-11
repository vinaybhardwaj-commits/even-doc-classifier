"""Catalogue learning per hospital (Addendum-1 item 3). Unknown printed titles -> Opus proposal + independent Gemini confirmation ->
agreed ones land in a NEW catalogue version file (never an old one, never taxonomy/form_catalogue.csv). Disagreements -> novelty/unresolved.json.
Network only via injected callables; nothing is called unless ctx.max_usd > 0 and ctx.novelty_proposals."""
import contextlib, csv, datetime, json, os, re, shutil, sys
from .config import read_jsonl, write_jsonl_atomic
from . import ledger as LG

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))   # flat modules (title_map) live in classifier/
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
BASE_CSV = os.path.join(REPO, "taxonomy", "form_catalogue.csv")
BASE_LABEL = "v1.3"
REPO_VERSIONS = os.path.join(REPO, "taxonomy", "versions")      # only ever written by promote(), on request
MIN_PAGES = 3
NON_FORM = {"SEPARATOR_OR_NON_RECORD", "BLANK_OR_STRUCK_THROUGH", "NOT_A_FORM_TITLE"}
_VER = re.compile(r"^form_catalogue_v1\.(\d+)\.csv$")


def catalogue_dir(ctx):
    """Learned versions live under <out>/catalogue; the repo taxonomy is only read (v1.3 base) and only written by promote()."""
    return getattr(ctx, "catalogue_dir", None) or ctx.p("catalogue")


def versions(d):
    """-> sorted [(minor, path)] of form_catalogue_v1.N.csv in d."""
    if not d or not os.path.isdir(d): return []
    return sorted((int(m.group(1)), os.path.join(d, f)) for f in os.listdir(d) for m in [_VER.match(f)] if m)


def active(ctx):
    """-> (csv path, label) of the newest version in ctx's catalogue dir, else the repo base catalogue (v1.3)."""
    v = versions(catalogue_dir(ctx))
    return (v[-1][1], f"v1.{v[-1][0]}") if v else (BASE_CSV, BASE_LABEL)


def label_of(path):
    m = _VER.match(os.path.basename(path)); return f"v1.{m.group(1)}" if m else BASE_LABEL


def _rows(path):
    with open(path, newline="", encoding="utf-8") as f: r = csv.DictReader(f); return list(r), list(r.fieldnames)


def catalogue_rows(path):
    """form_code -> row (first row of a code wins for name/family; hospital overlay rows carry the same fields)."""
    out = {}
    for r in _rows(path)[0]: out.setdefault(r["form_code"], r)
    return out


def title_map(ctx, path=None):
    """Title map for ctx.hospital from the active (or given) catalogue + prior learnings (extra variants, known letterheads -> NOT_A_FORM_TITLE)."""
    import title_map as TM
    from . import learning
    m = TM.load_title_map(path or active(ctx)[0], hospital=ctx.hospital)
    pr = learning.load_prior(ctx)
    for t, code in pr["title_variants"].items(): m.setdefault(t, code)
    for t in pr["letterheads"]: m.setdefault(t, "NOT_A_FORM_TITLE")
    return m


@contextlib.contextmanager
def use(ctx):
    """Make classifier.pipeline.stages (tier, unknown_titles) use the active catalogue version and the learnings for this run."""
    import title_map as TM
    orig = TM.load_title_map; tm = title_map(ctx)
    TM.load_title_map = lambda path=None, rows=None, hospital=None: dict(tm) if (path is None and rows is None) else orig(path or BASE_CSV, rows, hospital)
    try: yield tm
    finally: TM.load_title_map = orig


# ---------------------------------------------------------------- collection
def collect(ctx, C, P):
    """Unknown printed titles of this batch for ctx.hospital with >= MIN_PAGES pages -> {title: (ids, codes)}. Written to novelty/unknown_groups.json."""
    from classifier.pipeline import stages as S
    with use(ctx): g = S.unknown_titles(P, min_pages=MIN_PAGES)
    g = {t: v for t, v in g.items() if len(v[0]) >= MIN_PAGES}
    os.makedirs(os.path.dirname(ctx.novelty_report), exist_ok=True)
    json.dump({"hospital": ctx.hospital, "groups": {t: {"pages": len(v[0]), "sample_ids": v[0][:4], "model_codes": v[1]} for t, v in sorted(g.items())}},
              open(ctx.p("novelty", "unknown_groups.json"), "w"), indent=1)
    return g


class Meter:
    """Spend of this stage; with a ledger, room is what the whole run has left and every add is charged to the ledger."""
    def __init__(self, cap, led=None, stage="novelty"): self.cap, self.spent, self.led, self.stage = float(cap or 0), 0.0, led, stage
    def room(self): return self.led.remaining() > 0 if self.led else self.spent < self.cap
    def add(self, usd):
        usd = usd or 0; self.spent = round(self.spent + usd, 6)
        if self.led and usd > 0: self.led.charge(self.stage, usd)


def _code(s): return re.sub(r"[^A-Z0-9]+", "_", (s or "").upper()).strip("_")
def _name(s): return re.sub(r"[^A-Z0-9]+", " ", (s or "").upper()).strip()


def decision_of(p, cat):
    """Normalised comparable decision of a proposal: ('existing', CODE) | ('new', CODE, NAME) | None when unusable."""
    if not p: return None
    d = p.get("decision")
    if d == "existing":
        c = _code(p.get("existing_code"))
        return ("existing", c) if c and c in cat and c not in NON_FORM else None
    if d == "new":
        n = p.get("new") or {}; c = _code(n.get("code"))
        return ("new", c, _name(n.get("title"))) if c else None
    return None


def agree(a, b, cat):
    """Same decision: both map to the same existing form, or both new with the same code (or same name) modulo normalisation. -> agreed decision or None."""
    x, y = decision_of(a, cat), decision_of(b, cat)
    if not x or not y or x[0] != y[0]: return None
    if x[0] == "existing": return x if x[1] == y[1] else None
    if x[1] in cat: return None                       # "new" code that already exists is not a new form
    return x if (x[1] == y[1] or (x[2] and x[2] == y[2])) else None


def propose_all(ctx, groups, client, confirm, images, rows, meter, log=print):
    """-> (agreed [(title, ids, decision, opus proposal)], unresolved [..]). Stops when the meter's cap is reached."""
    from classifier.novelty import propose as PR
    cat = {r["form_code"]: r for r in rows}; agreed, unresolved = [], []
    for t, (ids, codes) in sorted(groups.items(), key=lambda kv: (-len(kv[1][0]), kv[0])):
        if not meter.room(): unresolved.append({"title": t, "pages": len(ids), "reason": "cap_reached"}); continue
        imgs = images(ids[:4])
        try: p, u = PR.propose(client, imgs, codes, rows)
        except Exception as e: unresolved.append({"title": t, "pages": len(ids), "reason": f"opus_error {type(e).__name__}"}); continue
        meter.add(PR.cost([u])["usd"] if u else 0)
        if p.get("decision") == "error": unresolved.append({"title": t, "pages": len(ids), "reason": "opus_error", "detail": str(p.get("reason"))[:120]}); continue
        if confirm is None: unresolved.append({"title": t, "pages": len(ids), "reason": "no_confirmer", "opus": p}); continue
        if not meter.room(): unresolved.append({"title": t, "pages": len(ids), "reason": "cap_reached", "opus": p}); continue
        try:
            g = confirm(t, imgs, codes, rows); usd = 0
            if isinstance(g, tuple): g, usd = g
            meter.add(usd)
        except Exception as e: unresolved.append({"title": t, "pages": len(ids), "reason": f"confirm_error {type(e).__name__}", "opus": p}); continue
        d = agree(p, g, cat)
        if d: agreed.append((t, ids, d, p))
        else: unresolved.append({"title": t, "pages": len(ids), "reason": "disagree", "opus": _brief(p), "gemini": _brief(g)})
    return agreed, unresolved


def _brief(p):
    n = (p or {}).get("new") or {}
    return {"decision": (p or {}).get("decision"), "existing_code": (p or {}).get("existing_code") or "", "code": n.get("code", ""), "title": n.get("title", "")}


# ---------------------------------------------------------------- new version
def write_version(ctx, agreed, base_path=None):
    """Write the next catalogue version (copy of the previous + agreed changes) into catalogue_dir and append the CHANGELOG. -> info dict or None."""
    if not agreed: return None
    d = catalogue_dir(ctx); os.makedirs(d, exist_ok=True)
    prev_path, prev_label = (base_path, label_of(base_path)) if base_path else active(ctx)
    rows, fields = _rows(prev_path)
    if "hospitals" not in fields: fields.append("hospitals")
    for r in rows: r.setdefault("hospitals", "")
    minor = max([m for m, _ in versions(d)] + [int(prev_label.split(".")[1]), 3]) + 1
    label, path = f"v1.{minor}", os.path.join(d, f"form_catalogue_v1.{minor}.csv")
    h = ctx.hospital; added_v, added_f = [], []
    def find(code, scope):
        return next((r for r in rows if r["form_code"] == code and (r.get("hospitals") or "").strip().upper() == scope), None)
    for t, ids, dec, prop in agreed:
        if dec[0] == "existing":
            code = dec[1]
            if any(_name(v) == _name(t) for r in rows if r["form_code"] == code for v in r["title_variants"].split(" | ")): continue
            ov = find(code, h)
            if ov: ov["title_variants"] = " | ".join([v for v in ov["title_variants"].split(" | ") if v] + [t])
            else:
                base = next(r for r in rows if r["form_code"] == code)
                rows.append({**{k: "" for k in fields}, **{k: base.get(k, "") for k in ("form_code", "form_name", "family", "vendor_code", "pulse_class", "untitled_cues")},
                             "title_variants": t, "pages": "0", "hospitals": h})
            added_v.append({"title": t, "form_code": code, "hospital": h})
        else:
            n = (prop.get("new") or {}); code = dec[1]
            if find(code, h): continue
            rows.append({**{k: "" for k in fields}, "form_code": code, "form_name": n.get("title") or code.replace("_", " ").title(), "family": n.get("family") or "OTHER",
                         "title_variants": " | ".join(dict.fromkeys([t] + [v for v in (n.get("title_variants") or []) if v])), "pages": "0",
                         "pulse_class": n.get("pulse_class") or "PATIENT_CHART", "untitled_cues": n.get("untitled_look", ""), "hospitals": h})
            added_f.append({"form_code": code, "title": t, "hospital": h})
    if not (added_v or added_f): return None
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(rows)
    os.replace(tmp, path)
    with open(os.path.join(d, "CHANGELOG.md"), "a", encoding="utf-8") as f:
        f.write(f"\n## {label} ({datetime.date.today().isoformat()}) hospital {h} (from {prev_label})\n")
        for x in added_f: f.write(f"- new form {x['form_code']} (hospital {h}): title variant \"{x['title']}\"\n")
        for x in added_v: f.write(f"- title variant \"{x['title']}\" -> {x['form_code']} (hospital {h})\n")
    return {"version": label, "path": path, "from": prev_label, "added_variants": added_v, "added_forms": added_f}


def stale_pages(ctx):
    """True when some page carries a catalogue_version older than the active (newest) version, e.g. a run killed between write_version and reclassify."""
    path, label = active(ctx)
    if path == BASE_CSV: return False
    n = int(label.split(".")[1])
    for r in read_jsonl(ctx.pages_jsonl):
        m = re.match(r"^v1\.(\d+)$", str(r.get("catalogue_version") or ""))
        if not m or int(m.group(1)) < n: return True
    return False


def learn(ctx, C, P, client=None, confirm=None, images=None):
    """Whole step: collect, (paid) propose + confirm, write new version, reclassify (also pages left on an older version by an interrupted run). -> info dict (also saved to novelty/learned.json)."""
    groups = collect(ctx, C, P)
    info = {"hospital": ctx.hospital, "groups": len(groups), "version_used": active(ctx)[1], "new_version": None, "unresolved": 0, "usd": 0.0}
    paid = ctx.max_usd > 0 and getattr(ctx, "novelty_proposals", False)
    unresolved = []
    confirm = confirm or getattr(ctx, "novelty_confirm", None)
    if paid and groups and confirm is None:
        # fail before spending: an Opus proposal nobody can confirm is wasted money (every title would end no_confirmer)
        unresolved = [{"title": "*", "groups": len(groups), "pages": sum(len(v[0]) for v in groups.values()), "reason": "no_confirmer"}]
    elif paid and groups and client is not None:
        pages = C.page_ids(P.pages)
        images = images or (lambda ids: [(C.jpeg_for_model(pages[i]), "jpeg") for i in ids])
        rows = _rows(active(ctx)[0])[0]; led = LG.sync(ctx); meter = Meter(ctx.max_usd, led)
        agreed, unresolved = propose_all(ctx, groups, client, confirm, images, rows, meter, ctx.log)
        info["usd"] = meter.spent
        ver = write_version(ctx, agreed)
        if ver:
            info["new_version"] = ver; info["reclassified"] = reclassify(ctx, ver["path"])
    elif groups: unresolved = [{"title": t, "pages": len(v[0]), "reason": "not_requested"} for t, v in sorted(groups.items())]
    if not info["new_version"] and stale_pages(ctx):
        path, label = active(ctx); info["reclassified"] = reclassify(ctx, path); info["resumed_reclassify"] = label
    info["unresolved"] = len([u for u in unresolved if u["reason"] != "not_requested"])
    for u in unresolved: u["hospital"] = ctx.hospital
    json.dump(unresolved, open(unresolved_path(ctx), "w"), indent=1)
    json.dump(info, open(ctx.p("novelty", "learned.json"), "w"), indent=1)
    return info


def promote(ctx, dest):
    """Explicit, reviewed step: copy this run's learned catalogue versions (and CHANGELOG) into dest, e.g. <repo>/taxonomy/versions. Never overwrites a different existing version. -> [copied file names]."""
    src = catalogue_dir(ctx); os.makedirs(dest, exist_ok=True); copied = []
    for _, p in versions(src):
        t = os.path.join(dest, os.path.basename(p))
        if os.path.exists(t):
            if open(t, "rb").read() != open(p, "rb").read(): raise SystemExit(f"promote: {t} exists with different content; not overwriting")
            continue
        shutil.copyfile(p, t); copied.append(os.path.basename(p))
    log = os.path.join(src, "CHANGELOG.md")
    if copied and os.path.exists(log):
        with open(os.path.join(dest, "CHANGELOG.md"), "a", encoding="utf-8") as f: f.write(open(log, encoding="utf-8").read())
    return copied


def make_gemini_confirmer(ctx=None, project="clinical-infra", region="asia-south1", client_factory=None):
    """Independent second opinion for a title group: Gemini on Vertex, same call pattern as pipeline.backends title_call. -> confirm(title, images, codes, rows) -> (proposal dict, est usd).
    The client is built lazily on first use; returns None when google.genai is not importable (callers then must not pay for Opus proposals)."""
    if client_factory is None:
        import importlib.util
        try:
            if importlib.util.find_spec("google.genai") is None: return None
        except (ImportError, ValueError): return None
    box = {}
    def confirm(title, images, codes, rows):
        from classifier.novelty import propose as PR
        import v3_readers
        if "c" not in box:
            if client_factory: box["c"] = client_factory()
            else:
                from google import genai; from google.genai import types
                box["c"] = (genai.Client(vertexai=True, project=project, location=region, http_options=types.HttpOptions(timeout=90_000)), types)
        c, types = box["c"]
        parts = [types.Part.from_bytes(data=b, mime_type=f"image/{f}") for b, f in images[:PR.MAX_SAMPLES]]
        prompt = PR.system_blocks(rows)[0]["text"] + f"\n{len(parts)} sample page(s) of one cluster. Panel guesses (code: votes): " + json.dumps(codes, sort_keys=True) + ". JSON only."
        r = c.models.generate_content(model=v3_readers.MODELS["gemini"], contents=parts + [prompt],
                                      config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0))
        return PR.parse(r.text), LG.EST["confirm_call"]
    return confirm


def unresolved_path(ctx):
    os.makedirs(ctx.p("novelty"), exist_ok=True); return ctx.p("novelty", "unresolved.json")


# ---------------------------------------------------------------- reclassify
PANEL_LIKE = ("pending_model", "unresolved", "panel_full", "panel_fallback", "opus_vote", "escalate")


def reclassify(ctx, version_path):
    """Re-run the title rule for pages decided by the panel (or pending) with the given version's title map. No model calls."""
    from classifier.pipeline import common as C, stages as S
    P = C.Paths(ctx.work, ctx.hospital); rows = read_jsonl(ctx.pages_jsonl)
    tm = title_map(ctx, version_path); cat = catalogue_rows(version_path); tr = S.title_rows(P); label = label_of(version_path); n = 0
    import title_map as TM
    for r in rows:
        r["catalogue_version"] = label
        if not (r.get("decided_by") in PANEL_LIKE or str(r.get("decided_by", "")).startswith("panel")): continue
        t = tr.get(r["id"]); code = tm.get(TM.norm(t.get("printed_title"))) if t else None
        if not code or code in NON_FORM or code not in cat: continue
        c = cat[code]
        r.update(form_code=code, form_name=c.get("form_name"), family=c.get("family"), pulse_class=c.get("pulse_class"), decided_by="title_rule"); n += 1
    write_jsonl_atomic(ctx.pages_jsonl, rows)
    return {"version": label, "reclassified": n}


# ---------------------------------------------------------------- report
def report_section(ctx):
    from . import learning
    path, label = active(ctx)
    learned = _load(ctx.p("novelty", "learned.json")); unres = _load(ctx.p("novelty", "unresolved.json")) or []
    nv = (learned or {}).get("new_version") or {}
    L = _load(ctx.p("learning", "learnings.json")) or {}
    return {"catalogue_version": label, "catalogue_file": os.path.basename(path), "hospital": ctx.hospital,
            "new_version": nv.get("version"), "new_forms": [x["form_code"] for x in nv.get("added_forms", [])],
            "updated_forms": sorted({x["form_code"] for x in nv.get("added_variants", [])}),
            "unresolved_proposals": len([u for u in unres if u.get("reason") != "not_requested"]), "unresolved": unres,
            "learnings": learning.summary(L)}


def _load(p):
    try: return json.load(open(p))
    except (OSError, ValueError): return None
