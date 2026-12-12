"""Merge external read outputs into ONE teacher-schema file keyed by the run's own page ids, for `--stages read --readers max-lanes --max-lanes-glob <out>`.
Sources: rx.jsonl (readextract schema: kind=read per page, kind=extract per document) and teacher rows ({page_id, engine, transcription, fields, identity}) from any number of globs
(teach out_*.jsonl incl. zen / bedrock). Source page ids are `<sha256>_<NNNN>` (0-based page) or `<sha16>_p<N>` (1-based page); both are mapped to (sha256, page0) and then to the id in pages.jsonl.
Per page the best row wins: opus (max-opus / opus / bedrock-opus) > bedrock sonnet > zen > older (max-sonnet, sonnet, ...); ties: a non-empty transcription, then the later source.
Strip variants (`..._s0`) and rows whose page is not in pages.jsonl are dropped (counted). No model calls."""
import argparse, collections, glob, json, os, re

RANK = (("opus", 0), ("bedrock-sonnet", 1), ("zen", 2))
_FULL = re.compile(r"^([0-9a-f]{64})_(\d+)$")
_SHORT = re.compile(r"^([0-9a-f]{8,63})_p(\d+)$")


def engine_rank(e):
    e = str(e or "").lower()
    for k, r in RANK:
        if k in e: return r
    return 3


def unwrap(v):
    if isinstance(v, dict) and "value" in v and set(v) <= {"value", "engine", "confidence", "evidence"}: return v["value"]
    if isinstance(v, dict): return {k: unwrap(x) for k, x in v.items()}
    if isinstance(v, list): return [unwrap(x) for x in v]
    return v


def page_key(pid, shas):
    """source page id -> (sha256, page0) or None."""
    m = _FULL.match(pid)
    if m: return m[1], int(m[2])
    m = _SHORT.match(pid)
    if m:
        full = shas.get(m[1][:16]) or next(iter({s for p, s in shas.items() if s.startswith(m[1])}), None)
        return (full, int(m[2]) - 1) if full and int(m[2]) >= 1 else None
    return None


def merge(pages, rx_path, globs, log=print, require_text=True):
    ids = {(p["sha256"], p["page"]): p["id"] for p in pages if p.get("sha256")}
    shas = {s[:16]: s for s, _ in ids}
    cand, c = {}, collections.Counter()

    def offer(key, row, order):
        c["seen"] += 1
        pid = ids.get(key)
        if pid is None: c["not_in_pages"] += 1; return
        t = (0 if (row.get("transcription") or "").strip() else 1, engine_rank(row.get("engine")), -order)
        if pid not in cand or t < cand[pid][0]: cand[pid] = (t, {**row, "page_id": pid})

    order = 0
    if rx_path and os.path.exists(os.path.expanduser(rx_path)):
        exts, reads = [], []
        for l in open(os.path.expanduser(rx_path), encoding="utf-8", errors="replace"):
            try: r = json.loads(l)
            except ValueError: c["malformed"] += 1; continue
            (reads if r.get("kind") == "read" else exts if r.get("kind") == "extract" else []).append(r)
        one = {}
        for e in exts:                                # a document extract belongs to a page only when it covers exactly one page
            pids = e.get("page_ids") or []
            if len(pids) == 1 and isinstance(e.get("fields"), dict): one[pids[0]] = e
        for r in reads:
            k = page_key(str(r.get("id")), shas)
            if not k or not isinstance(r.get("text"), str): c["rx_unmapped"] += 1; continue
            e = one.get(r["id"]) or {}
            offer(k, {"engine": r.get("engine"), "transcription": r["text"], "fields": unwrap(e.get("fields")) if e else {}, "identity": unwrap(e.get("identity")) if e else {}}, order)
        order += 1
    for pat in globs:
        for f in sorted(glob.glob(os.path.expanduser(pat))):
            for l in open(f, encoding="utf-8", errors="replace"):
                if not l.strip(): continue
                try: r = json.loads(l)
                except ValueError: c["malformed"] += 1; continue
                pid = r.get("page_id") if isinstance(r, dict) else None
                if not isinstance(pid, str) or not isinstance(r.get("transcription"), str) or any(r.get(k) is not None and not isinstance(r.get(k), dict) for k in ("fields", "identity")): c["malformed"] += 1; continue
                k = page_key(pid, shas)
                if not k: c["unmapped_id"] += 1; continue          # strip variants (_s0) land here
                offer(k, r, order); order += 1
    rows = [r for _, r in (cand[p] for p in sorted(cand))]
    if require_text:                    # a read with no stored page text (identity-only pass) is not a read: the page stays read_pending until a text read exists
        n0 = len(rows); rows = [r for r in rows if (r.get('transcription') or '').strip()]; c['empty_text_dropped'] = n0 - len(rows)
    by = collections.Counter(r.get("engine") for r in rows)
    log(f"read_merge: {len(rows)} pages from {c['seen']} rows; engines {dict(by)}; dropped {dict((k, v) for k, v in c.items() if k != 'seen')}")
    return rows, {"pages": len(rows), "engines": dict(by), **{k: v for k, v in c.items()}}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m classifier.run.read_merge")
    ap.add_argument("--pages", required=True); ap.add_argument("--rx"); ap.add_argument("--glob", action="append", default=[]); ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    pages = [json.loads(l) for l in open(a.pages) if l.strip()]
    rows, summ = merge(pages, a.rx, a.glob)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out + ".tmp", "w", encoding="utf-8") as f:
        for r in rows: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(a.out + ".tmp", a.out)
    print(json.dumps(summ))


if __name__ == "__main__":
    main()
