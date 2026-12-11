"""Stage `ingest`: source -> ctx.ingest_manifest (+ ctx.files_jsonl). Dedupe by sha256, hospital filter, vendor. Idempotent, atomic rewrite."""
import hashlib, os, re
from .folders import hints_of_folders
from .config import HOSPITALS, read_jsonl, write_jsonl_atomic

KINDS = {".pdf": "pdf", ".png": "image", ".jpg": "image", ".jpeg": "image", ".tif": "image", ".tiff": "image"}
SHA_OK = re.compile(r"^[0-9a-f]{64}$")


def hospitals_of(rel):
    """Set of hospital codes whose path hint appears in the path (lower-cased substring)."""
    low = (rel or "").lower()
    return {c for c, h in HOSPITALS.items() if any(x in low for x in h["path_hints"])}


def vendor_of(rel, hospital):
    """Second path segment under the hospital root folder (best effort). The root folder is the first segment carrying a hint for `hospital`, else the first segment."""
    segs = [s for s in (rel or "").replace("\\", "/").split("/") if s]
    hints = HOSPITALS[hospital]["path_hints"]
    root = next((i for i, s in enumerate(segs) if any(h in s.lower() for h in hints)), 0)
    return segs[root + 1] if len(segs) > root + 2 else None      # the last segment is the file name, not a vendor


def _sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


def _dir_rows(root, previous):
    """Hash the files under a directory. A file whose rel/size/mtime matches the previous manifest keeps its sha (no re-hash)."""
    prev = {(r.get("rel"), r.get("size"), r.get("mtime")): r.get("sha256") for r in previous}
    for r in previous:
        for rel, (sz, mt) in (r.get("path_stats") or {}).items(): prev[(rel, sz, mt)] = r.get("sha256")
    out = []
    for d, dirs, files in os.walk(root):
        dirs.sort()
        for fn in sorted(files):
            ext = os.path.splitext(fn)[1].lower()
            if ext not in KINDS: continue
            p = os.path.join(d, fn); st = os.stat(p); rel = os.path.relpath(p, os.path.dirname(os.path.abspath(root)))
            sha = prev.get((rel, st.st_size, int(st.st_mtime))) or _sha_file(p)
            out.append({"rel": rel, "size": st.st_size, "mtime": int(st.st_mtime), "kind": KINDS[ext], "sha256": sha, "object": os.path.abspath(p), "status": "exists"})
    return out


def _gcs_manifest(uri):
    from google.cloud import storage
    bucket, _, prefix = uri[5:].partition("/")
    name = prefix if prefix.endswith(".jsonl") else (prefix.rstrip("/") + "/manifest.jsonl").lstrip("/")
    import json
    blob = storage.Client().bucket(bucket).blob(name)
    return [json.loads(l) for l in blob.download_as_text().splitlines() if l.strip()]


def gcs_bucket(source):
    return source[5:].partition("/")[0] if source and source.startswith("gs://") else None


def load_rows(ctx, previous=(), gcs_read=None):
    s = ctx.source
    if not s: raise SystemExit("ingest: --source is required")
    if s.startswith("gs://"): return (gcs_read or _gcs_manifest)(s)
    if os.path.isdir(s): return _dir_rows(s, previous)
    if os.path.isfile(s): return read_jsonl(s)
    raise SystemExit(f"ingest: source not found: {s}")


def _folder(rel): return os.path.dirname((rel or "").replace("\\", "/"))


def run(ctx, gcs_read=None, **_):
    rows = load_rows(ctx, read_jsonl(ctx.ingest_manifest), gcs_read)
    groups, dup, other, unknown, bad = {}, 0, 0, 0, 0
    for r in rows:
        sha = r.get("sha256")
        if not (isinstance(sha, str) and SHA_OK.match(sha)): bad += 1; continue
        hs = hospitals_of(r.get("rel"))
        if hs and ctx.hospital not in hs: other += 1; continue          # belongs only to another hospital: dropped
        rels = list(r.get("paths") or [r.get("rel")])
        g = groups.get(sha)
        if g is None:
            if not hs: unknown += 1
            groups[sha] = g = {"row": r, "hs": bool(hs), "paths": [], "stats": {}}
        else: dup += 1
        for rel in rels:
            if rel not in g["paths"]: g["paths"].append(rel)
        g["stats"].update(r.get("path_stats") or {})
        if r.get("rel") is not None: g["stats"].setdefault(r["rel"], [r.get("size"), r.get("mtime")])
    out = []
    for sha, g in groups.items():
        r, paths = g["row"], sorted(p for p in g["paths"] if p)
        if not paths: paths = [r.get("rel")]
        folders = list(dict.fromkeys(_folder(p) for p in paths))
        batches = list(dict.fromkeys(vendor_of(p, ctx.hospital) or "" for p in paths))
        row = {**r, "rel": paths[0], "paths": paths, "folders": folders, "batches": batches,
               "duplicate_across_folders": len(folders) > 1 or len(batches) > 1,
               "hospital": ctx.hospital if g["hs"] else (r.get("hospital") or None), "vendor": vendor_of(paths[0], ctx.hospital)}
        if len(paths) > 1 and g["stats"]: row["path_stats"] = {p: g["stats"][p] for p in paths if p in g["stats"]}
        out.append(row)
    out.sort(key=lambda r: (r.get("rel") or "", r["sha256"]))
    write_jsonl_atomic(ctx.ingest_manifest, out)
    frows = []
    for r in out:
        hints = hints_of_folders(r["folders"])
        frows.append({"file": r["rel"], "sha256": r["sha256"], "batch": ("" if os.path.basename(_folder(r["rel"])) == (r.get("vendor") or "\0") else _folder(r["rel"])), "vendor": r.get("vendor") or "", "rel": r["rel"], "source": ctx.source,
                      "paths": r["paths"], "folders": r["folders"], "batches": r["batches"], "duplicate_across_folders": r["duplicate_across_folders"],
                      "folder_hint": hints[0] if hints else None, "folder_hints": hints})
    write_jsonl_atomic(ctx.files_jsonl, frows)
    info = {"rows": len(out), "duplicates": dup, "duplicate_across_folders": sum(r["duplicate_across_folders"] for r in out),
            "dropped_other_hospital": other, "hospital_unknown": unknown, "bad_sha": bad}
    ctx.log(f"ingest: {info}")
    return info
