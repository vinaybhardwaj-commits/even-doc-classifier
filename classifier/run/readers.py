"""Reader slots for the read stage: ingest external teacher-schema JSONL (max-lanes, modal-ft) and convert to readextract records."""
import glob, json, os
from classifier.readextract import external, pipeline, pipeline21, router


def load_rows(pattern):
    """glob of JSONL files -> ({page_id: last valid row}, n_files, n_malformed_rows). Torn/garbled lines and invalid rows count as malformed."""
    rows, bad, files = {}, 0, sorted(glob.glob(os.path.expanduser(pattern)))
    for f in files:
        for line in open(f, encoding="utf-8", errors="replace"):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if external.valid_row(r):
                rows[r["page_id"]] = r      # duplicate page rows: the last valid one wins
            else:
                bad += 1
    return rows, len(files), bad


def classify_pages(pages):
    """-> (cls_of, label_of, docs {doc_id: [page]}, doc_of {page_id: doc_id}). Blank-flagged pages are class BLANK."""
    label_of = {p["id"]: p.get("form_code") for p in pages}
    cls_of = {i: (router.resolve_class(l) if l else "OTHER") for i, l in label_of.items()}
    for p in pages:
        if p.get("blank"):
            cls_of[p["id"]] = "BLANK"
    docs = pipeline.build_documents([{**p, "file": p.get("sha256")} for p in pages], cls_of)
    return cls_of, label_of, docs, {p["id"]: d for d, ps in docs.items() for p in ps}


def readable(cls):
    return cls != "BLANK" and router.reads(cls)


def ingest(slot, rows, pages, cls_of, label_of, docs, doc_of, taken):
    """Convert rows for pages not yet in `taken` (dict page_id -> PageResult). Mutates `taken`. -> counts."""
    n = {"rows": len(rows), "taken": 0, "not_in_input": 0, "not_readable": 0}
    ids = {p["id"] for p in pages}
    for pid, row in rows.items():
        if pid not in ids:
            n["not_in_input"] += 1
        elif not readable(cls_of[pid]):
            n["not_readable"] += 1
        elif pid not in taken:
            d = doc_of[pid]
            page = next(p for p in docs[d] if p["id"] == pid)
            taken[pid] = (slot, external.page_result(slot, row, page, d, label_of[pid], cls_of[pid], pipeline.doc_class(docs[d], cls_of)))
            n["taken"] += 1
    return n


def records(taken, docs, cls_of, done_reads, done_docs):
    """-> (read records, extract records) not yet in the output. An extract needs every readable page of its document to have an external result."""
    reads = [pipeline21.read_record(pr) for _, pr in taken.values() if pr.id not in done_reads]
    exts = []
    for d, ps in docs.items():
        cls = pipeline.doc_class(ps, cls_of)
        if d in done_docs or router.extract_plan(cls) is None:
            continue
        need = [p["id"] for p in ps if readable(cls_of[p["id"]])]
        if need and all(i in taken for i in need):
            res = [taken[i][1] for i in need]
            if any(r.norm is not None for r in res):
                exts.append(pipeline21.extract_record(d, cls, [p["id"] for p in ps], res))
    return reads, exts
