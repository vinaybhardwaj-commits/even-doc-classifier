"""Document-level linking: split each scanned file into its documents (the filing package's segmentation: run.readers.classify_pages ->
readextract.pipeline.build_documents -> classifier.segment) and give every document its own identity row, so the resolver and PATH B
decide per document (that document's pages only) with the file's folder as context.

Unit naming: a single-document file stays one unit (file name and sha256 unchanged). A multi-document file becomes one unit per
non-blank document: file "<file>#p<first>-<last>", sha256 "<sha>#<first>-<last>" (1-based pages, as the identity rows number them)."""
import json, glob, os
from collections import defaultdict


def load_pages(*paths):
    """pages.jsonl files / globs -> {sha256: [page row]} (deduped on page id)."""
    seen, by = set(), defaultdict(list)
    for pat in paths:
        for path in sorted(glob.glob(os.path.expanduser(pat))):
            for l in open(path):
                if not l.strip(): continue
                j = json.loads(l)
                key = j.get("id") or (j.get("sha256"), j.get("page"))
                if key in seen or not j.get("sha256"): continue
                seen.add(key); by[j["sha256"]].append(j)
    return by


def doc_ranges(page_rows):
    """One file's classified pages (page numbers 0-based) -> [{start, end, cls, blank}] with 1-based inclusive page numbers."""
    from ..run import readers
    cls_of, _, docs, _ = readers.classify_pages(page_rows)
    out = []
    for did, ps in docs.items():
        ps = sorted(ps, key=lambda p: p["page"])
        out.append({"start": ps[0]["page"] + 1, "end": ps[-1]["page"] + 1, "blank": all(cls_of[p["id"]] == "BLANK" for p in ps),
                    "cls": next((cls_of[p["id"]] for p in ps if cls_of[p["id"]] != "BLANK"), "BLANK")})
    return sorted(out, key=lambda d: d["start"])


def _doc_row(row, sha, start, end):
    fields0 = ("uhid", "ip_number", "patient_name", "age_sex", "hospital", "document_date", "dob", "mobile")
    src = row.get("pages")
    if not src: src = [{"page": 1, **{k: row.get(k, "") for k in fields0}}]      # a file-level identity row (no per-page reads) is page 1's read
    pages = [p for p in src if isinstance(p.get("page"), int) and start <= p["page"] <= end]
    out = {"sha256": sha, "src": row.get("src", ""), "pages": pages, "pages_read": len(pages)}
    fields = ("uhid", "ip_number", "patient_name", "age_sex", "hospital", "document_date", "dob", "mobile")
    for k in fields: out[k] = pages[0].get(k, "") if pages else ""
    for p in pages[1:]:
        if out["uhid"]: break
        for k in fields: out[k] = out[k] or p.get(k, "")
    return out


def split(files, ids, pages_by_sha):
    """files: [{file, sha256, batch, ...}], ids: sha -> identity row. -> (unit files, unit ids, unit_map {unit file: info}, n_blank_docs).
    unit_map[unit] = {file, sha256, start, end, cls, n_docs} (start/end None for an unsplit file)."""
    ranges, units, uids, umap, nblank = {}, [], {}, {}, 0
    for f in files:
        sha = f["sha256"]
        if sha not in ranges:
            ranges[sha] = doc_ranges(pages_by_sha[sha]) if sha in pages_by_sha else []
        rs = ranges[sha]
        row = ids.get(sha)
        live = [r for r in rs if not r["blank"]]
        if row is None or len(live) <= 1:
            units.append(f); umap[f["file"]] = {"file": f["file"], "sha256": sha, "start": None, "end": None, "cls": (live[0]["cls"] if live else None), "n_docs": 1}
            if row is not None: uids[sha] = row
            continue
        nblank += len(rs) - len(live)
        for r in live:
            u = {**f, "file": f"{f['file']}#p{r['start']}-{r['end']}", "sha256": f"{sha}#{r['start']}-{r['end']}"}
            units.append(u); uids[u["sha256"]] = _doc_row(row, u["sha256"], r["start"], r["end"])
            umap[u["file"]] = {"file": f["file"], "sha256": sha, "start": r["start"], "end": r["end"], "cls": r["cls"], "n_docs": len(live)}
    return units, uids, umap, nblank
