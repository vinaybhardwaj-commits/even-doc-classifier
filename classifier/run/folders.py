"""Case-folder names: recorded, never trusted. Hints are weak corroboration only; identity comes from pages."""
import collections, itertools, re

_PFX = re.compile(r"^\s*uhid[\s:_#-]*", re.I)
_CODE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{1,4}\d{2,4})\s*[-/_ ]\s*(\d{4,8})(?![0-9])")
_PLAIN = re.compile(r"^\d{5,7}$")


def parse_folder_hint(name):
    """'AH0000-000001' / 'AH0000/000001' / 'UHID 100001' / '100001' -> normalised hint, else None."""
    s = (name or "").replace("\\", "/").rstrip("/").split("/")[-1] if name and "/" not in name.strip() else (name or "")
    s = _PFX.sub("", s.strip())
    m = _CODE.search(s)
    if m: return f"{m.group(1).upper()}-{m.group(2)}"
    return s if _PLAIN.match(s) else None


def hints_of_folders(folders):
    """Folder paths -> ordered unique hints (hint parsed from the last path segment)."""
    out = []
    for f in folders or []:
        h = parse_folder_hint((f or "").replace("\\", "/").rstrip("/").split("/")[-1])
        if h and h not in out: out.append(h)
    return out


def _norm(u):
    s = re.sub(r"[^A-Za-z0-9]", "", str(u or "")).upper()
    m = re.match(r"^(.*?)(\d+)$", s)
    return (m.group(1), m.group(2).lstrip("0")) if m else (s, "")


def hint_matches(hint, uhid):
    a, b = _norm(hint), _norm(uhid)
    if a == b: return True
    return (not a[0] or not b[0]) and a[1] == b[1] and a[1] != ""   # plain-number hint vs prefixed UHID


def folder_flags(files, results):
    """files: files.jsonl rows; results: resolver results rows -> dict (counts + folder ids only inside lists use raw folder names; callers anonymise)."""
    by_key = {}
    for r in results:
        for k in (r.get("sha256"), r.get("file")):
            if k: by_key.setdefault(k, r)
    uhid = {}
    for f in files:
        r = by_key.get(f.get("sha256")) or by_key.get(f.get("file"))
        if r and r.get("status") == "linked" and r.get("patient_uhid"): uhid[f["sha256"]] = r["patient_uhid"]
    per_folder = collections.defaultdict(lambda: collections.defaultdict(set))   # folder -> sha -> {uhid}
    for f in files:
        for d in f.get("folders") or []:
            if f["sha256"] in uhid: per_folder[d][f["sha256"]] = uhid[f["sha256"]]
    pairs, misfiled, dup_files = set(), [], 0
    for f in files:
        fl = sorted(set(f.get("folders") or []))
        if len(fl) < 2 and not f.get("duplicate_across_folders"): continue
        dup_files += 1
        pairs.update(itertools.combinations(fl, 2))
        a = uhid.get(f["sha256"])
        if not a: continue
        for d in fl:
            others = collections.Counter(u for s, u in per_folder[d].items() if s != f["sha256"])
            if others and others.most_common(1)[0][0] != a:
                misfiled.append({"sha256": f["sha256"], "folder": d, "flag": "misfiled_copy"})
    agree = dis = nolink = 0
    for f in files:
        hs = f.get("folder_hints") or ([f["folder_hint"]] if f.get("folder_hint") else [])
        if not hs: continue
        u = uhid.get(f["sha256"])
        if not u: nolink += 1
        elif any(hint_matches(h, u) for h in hs): agree += 1
        else: dis += 1
    n = agree + dis
    return {"duplicate_files": dup_files, "folder_pairs": [list(p) for p in sorted(pairs)], "misfiled_copies": misfiled,
            "hint": {"agree": agree, "disagree": dis, "unlinked_with_hint": nolink, "disagree_rate": round(dis / n, 4) if n else 0.0}}
