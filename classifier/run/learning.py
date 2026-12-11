"""Learning log (Addendum-1 item 4): each batch writes out/learning/learnings.json; the next run loads it (ctx.learnings_in, else repo learning/<hospital>.json).
No patient values: UHID patterns are shape classes, folders are hashed ids, issuers are institution strings."""
import collections, hashlib, json, os, re
from .config import read_jsonl

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SCHEMA = 1


def shape(u):
    """UHID -> shape class only (letters A, digits 9, separators kept), e.g. AH0000-000001 -> AA9999-999999."""
    return re.sub(r"[0-9]", "9", re.sub(r"[A-Za-z]", "A", str(u or "")))


def prior_path(ctx): return getattr(ctx, "learnings_in", None) or os.path.join(REPO, "learning", f"{ctx.hospital}.json")
def out_path(ctx): return ctx.p("learning", "learnings.json")


def _load(p):
    try: return json.load(open(p))
    except (OSError, ValueError): return None


def load_prior(ctx):
    """-> {title_variants: {NORM TITLE: code}, letterheads: [NORM], issuers: [name]} from the prior learnings file (empty when absent)."""
    import title_map as TM
    d = _load(prior_path(ctx)) or {}; tv = {}
    for x in d.get("new_title_variants", []):
        if x.get("hospital") in (None, "", ctx.hospital) and x.get("title") and x.get("form_code"): tv[TM.norm(x["title"])] = x["form_code"]
    return {"title_variants": tv, "letterheads": sorted({TM.norm(s) for s in d.get("known_letterheads", []) if s}),
            "issuers": sorted({x["name"] for x in d.get("outside_institution_issuers", []) if x.get("name")})}


def _fid(f): return "F" + hashlib.sha1(str(f).encode()).hexdigest()[:8]


def build(ctx):
    L = {"schema_version": SCHEMA, "hospital": ctx.hospital, "new_forms": [], "new_title_variants": [], "misread_uhid_patterns": [],
         "mixed_or_misfiled_folders": {"count": 0, "folder_ids": []}, "outside_institution_issuers": [], "known_letterheads": []}
    prior = _load(prior_path(ctx)) or {}
    learned = _load(ctx.p("novelty", "learned.json")) or {}
    nv = learned.get("new_version") or {}
    L["new_forms"] = prior.get("new_forms", []) + [{**x, "version": nv.get("version")} for x in nv.get("added_forms", [])]
    L["new_title_variants"] = prior.get("new_title_variants", []) + [{**x, "version": nv.get("version")} for x in nv.get("added_variants", [])] + \
        [{"title": x["title"], "form_code": x["form_code"], "hospital": x["hospital"], "version": nv.get("version")} for x in nv.get("added_forms", [])]
    seen = set(); L["new_title_variants"] = [x for x in L["new_title_variants"] if not ((x["title"], x["form_code"], x.get("hospital")) in seen or seen.add((x["title"], x["form_code"], x.get("hospital"))))]
    L["known_letterheads"] = sorted(set(prior.get("known_letterheads", [])))
    pat = collections.Counter((shape(r.get("read_uhid")), shape(r.get("registry_uhid") or r.get("uhid"))) for r in read_jsonl(os.path.join(ctx.resolve_dir, "results.jsonl"))
                              if r.get("read_uhid") and (r.get("registry_uhid") or r.get("uhid")) and r.get("read_uhid") != (r.get("registry_uhid") or r.get("uhid"))
                              and any("uhid" in str(f) and ("misread" in str(f) or "corrected" in str(f) or "fuzzy" in str(f)) for f in r.get("flags") or []))
    L["misread_uhid_patterns"] = [{"read_shape": a, "registry_shape": b, "count": n} for (a, b), n in sorted(pat.items(), key=lambda kv: (-kv[1], kv[0]))]
    ff = _load(os.path.join(ctx.resolve_dir, "folder_flags.json"))
    if ff:
        items = ff if isinstance(ff, list) else [x for k, v in ff.items() if isinstance(v, list) for x in v]
        ids = sorted({_fid(x.get("folder") or x.get("folder_id") or x) if isinstance(x, dict) else _fid(x) for x in items})
        L["mixed_or_misfiled_folders"] = {"count": len(ids), "folder_ids": ids}
    own = (ctx.hospital or "").upper(); names = {}
    from .config import HOSPITALS
    own_names = {own, HOSPITALS.get(ctx.hospital, {}).get("name", "").upper()}
    c = collections.Counter()
    for r in read_jsonl(ctx.identity_jsonl):
        h = " ".join(str(r.get("hospital") or "").split())
        if not h or "error" in r: continue
        u = h.upper()
        if u in own_names or (own and own in u.split()) or any(n and n in u for n in own_names if len(n) > 6): continue
        c[h] += 1
    for x in prior.get("outside_institution_issuers", []): c[x["name"]] += 0
    L["outside_institution_issuers"] = [{"name": n, "count": k} for n, k in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))]
    return L


def save(ctx):
    L = build(ctx); p = out_path(ctx); os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"; json.dump(L, open(tmp, "w"), indent=1, ensure_ascii=False); os.replace(tmp, p)
    lo = getattr(ctx, "learnings_out", None)
    if lo:
        if lo is True: lo = os.path.join("learning", f"{ctx.hospital}.json")
        dst = os.path.join(REPO, lo) if not os.path.isabs(lo) else lo
        if os.path.isdir(dst) or lo.endswith(("/", os.sep)): dst = os.path.join(dst, f"{ctx.hospital}.json")
        os.makedirs(os.path.dirname(dst), exist_ok=True); json.dump(L, open(dst + ".tmp", "w"), indent=1, ensure_ascii=False); os.replace(dst + ".tmp", dst)
    return L


def summary(L):
    if not L: return {}
    return {"new_forms": len(L.get("new_forms", [])), "new_title_variants": len(L.get("new_title_variants", [])),
            "misread_uhid_patterns": sum(x["count"] for x in L.get("misread_uhid_patterns", [])),
            "mixed_or_misfiled_folders": (L.get("mixed_or_misfiled_folders") or {}).get("count", 0),
            "outside_institution_issuers": len(L.get("outside_institution_issuers", []))}
