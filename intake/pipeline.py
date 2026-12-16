"""Batch intake: render -> title rule / Gemini classify -> identifier extraction -> split -> filing records -> manifest + summary.
Logs: sha256 prefixes, batch ids and counts only."""
import json, logging, collections
from concurrent.futures import ThreadPoolExecutor
from mrdcommon.store import update_json, PreconditionFailed
from .vendor import classifier_v3 as V3
from .render import render_pages
from .parse import parse_extract, parse_classify
from .segment import split_documents
from .filing import build_record
from upload.batches import mkey, now

log = logging.getLogger("mrd.intake")
PROCESSABLE = ("received", "queued", "processed", "needs_attention", "failed")   # reruns allowed; duplicates and unfinished uploads are not


def _retry(fn, tries=2):
    for i in range(tries):
        try:
            return fn()
        except Exception:
            if i == tries - 1:
                raise


def read_page(jpeg, reader, tmap, codes):
    """One page -> dict with form_code, decided_by, identifiers. Never raises."""
    rec = {"form_code": None, "decided_by": None, "tier": None, "uhid": None, "ip_number": None, "admission_date": None,
           "discharge_date": None, "printed_title": "", "is_blank": False, "unknown_title": False, "error": None}
    try:
        ex = parse_extract(_retry(lambda: reader.extract(jpeg)))
        rec.update({k: ex[k] for k in ("uhid", "ip_number", "admission_date", "discharge_date", "printed_title", "is_blank")})
        if not ex["parsed"]:
            rec["error"] = "extract_unparsed"
    except Exception:
        rec["error"] = "extract_failed"
    rec["unknown_title"] = V3.is_unknown_title(rec["printed_title"], tmap)   # catalogue gap; recorded per batch, no model call
    form = V3.title_rule(rec["printed_title"], tmap)
    if form:
        rec.update(form_code=form, decided_by="title_rule", tier=1)
        return rec
    rec["tier"] = 2
    if rec["is_blank"]:
        rec.update(form_code="BLANK_OR_STRUCK_THROUGH", decided_by="gemini_only")
        return rec
    try:
        c = parse_classify(_retry(lambda: reader.classify(jpeg)), codes)
        if c["form_code"]:
            rec.update(form_code=V3.MERGE.get(c["form_code"], c["form_code"]), decided_by="gemini_only")
            if not rec["printed_title"] and c["printed_title"]:
                rec["printed_title"] = c["printed_title"]
                rec["unknown_title"] = V3.is_unknown_title(c["printed_title"], tmap)
        else:
            rec["error"] = rec["error"] or "classify_invalid"
    except Exception:
        rec["error"] = rec["error"] or "classify_failed"
    return rec


def _claim(store, batch_id, sha):
    """Once-only guard for a late single-file run: True if this run owns the file. A finished or running claim is kept; a failed one may be retaken."""
    key = f"work/intake/{batch_id}/claims/{sha}.json"
    cur, gen = store.get_json_gen(key)
    if cur and cur.get("state") != "failed":
        return False
    try:
        store.put_json(key, {"state": "running", "at": now()}, if_generation=gen)
    except PreconditionFailed:
        return False
    return True


def run_batch(store, batch_id, reader, workers=8, only_sha=None, once=False):
    m = store.get_json(mkey(batch_id))
    if not m:
        raise SystemExit("batch not found")
    cat = V3.load_catalogue()
    tmap = V3.title_map(cat)
    _, codes = V3.catalogue_prompt()
    base = f"work/intake/{batch_id}"
    order = {f["sha256"]: i for i, f in enumerate(m["files"])}
    all_pages, second, unknown, records, status = [], [], [], [], {}
    for f in m["files"]:
        sha = f["sha256"]
        if f["status"] not in PROCESSABLE or (only_sha and sha != only_sha):
            continue
        if f["status"] == "failed" and f.get("closed_incomplete") is True:
            continue                                       # failed at close, never uploaded here; a retry batch owns it, not this one
        if once and not _claim(store, batch_id, sha):
            log.info("already claimed batch=%s sha=%s", batch_id, sha[:12])
            continue
        try:
            data = store.get_bytes(f"inbox/objects/{sha}.{f['ext']}")
            jpegs = render_pages(data, f["ext"])
            for i, j in enumerate(jpegs, 1):
                store.put_bytes(f"{base}/{sha}/p{i:03d}.jpg", j, "image/jpeg")
            with ThreadPoolExecutor(workers) as ex:
                pages = list(ex.map(lambda j: read_page(j, reader, tmap, codes), jpegs))
        except Exception as e:
            log.error("file failed batch=%s sha=%s err=%s", batch_id, sha[:12], type(e).__name__)
            status[sha] = "failed"
            if once:
                store.put_json(f"{base}/claims/{sha}.json", {"state": "failed", "at": now()})
            continue
        for i, p in enumerate(pages, 1):
            row = {"batch_id": batch_id, "sha256": sha, "page": i, **p}
            all_pages.append(row)
            if p["unknown_title"]:
                unknown.append({"batch_id": batch_id, "sha256": sha, "page": i, "page_id": f"{sha}_p{i:03d}", "unknown_title": p["printed_title"]})
            if p["decided_by"] == "gemini_only":
                second.append({"batch_id": batch_id, "sha256": sha, "page": i, "image": f"{base}/{sha}/p{i:03d}.jpg", "gemini_form_code": p["form_code"]})
            elif p["form_code"] is None:
                second.append({"batch_id": batch_id, "sha256": sha, "page": i, "image": f"{base}/{sha}/p{i:03d}.jpg", "gemini_form_code": None})
        for a, b in split_documents(pages):
            r = build_record(batch_id, m["operator"], m["site"], sha, a, b, pages[a - 1:b], cat, now())
            records.append(r)
            store.put_json(f"filed/records/{batch_id}/{r['doc_id']}.json", r)
        bad = any(p["error"] for p in pages)
        status[sha] = "needs_attention" if bad else "processed"
        if once:
            store.put_json(f"{base}/claims/{sha}.json", {"state": "done", "at": now()})
    # Merge with earlier runs (a --sha256 rerun must not drop the other files' rows).
    def merged(name, new):
        key = f"{base}/{name}"
        old = [json.loads(l) for l in store.get_bytes(key).decode().splitlines() if l.strip()] if store.exists(key) else []
        rows = [r for r in old if r["sha256"] not in set(status)] + new
        rows.sort(key=lambda r: (order.get(r["sha256"], len(order)), r["page"]))   # manifest file order, then page
        store.put_bytes(key, "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows).encode(), "application/x-ndjson")
        return rows
    all_rows = merged("pages.jsonl", all_pages)
    second_rows = merged("needs_second_read.jsonl", second)
    unknown_rows = merged("unknown_titles.jsonl", unknown)

    def upd(cur):
        for f in cur["files"]:
            if f["sha256"] in status:
                f["status"] = status[f["sha256"]]
        return cur
    m = update_json(store, mkey(batch_id), upd)
    flags = collections.Counter(fl for r in records for fl in r["flags"])
    summary = {"batch_id": batch_id, "completed_at": now(), "files": len(m["files"]), "files_processed": sum(1 for s in status.values() if s == "processed"),
               "files_needs_attention": sum(1 for s in status.values() if s != "processed"), "duplicates": sum(1 for f in m["files"] if f["status"] == "duplicate"),
               "pages": len(all_rows), "documents": len(records), "pages_needing_second_read": len(second_rows), "unknown_titles": len(unknown_rows), "flags": dict(flags)}
    store.put_json(f"filed/summaries/{batch_id}.json", summary)
    log.info("batch done batch=%s %s", batch_id, json.dumps({k: v for k, v in summary.items() if k != "flags"}))
    return summary
