"""The nine stages. Every stage reads and writes only under the batch dir and skips work already in its output."""
import collections, csv, json, os, random, re, sys, time

import title_map, v3_readers
from classifier.ingest.format_router import SHA_RE
from . import common as C
from .common import Paths, JsonlWriter, read_jsonl, ok_ids

_CODES = None
def catalogue():
    """-> (prompt text, valid form codes). The prompt is built once so every call's system text is byte-identical."""
    global _CODES
    if _CODES is None:
        text, codes = v3_readers.catalogue_prompt("forms")
        _CODES = (text + '\nReply with only this JSON, no other words: {"form_code": "<code>"}', set(codes))
    return _CODES

USER = "Classify this page. Reply with only the JSON object, no other words."


# ---------------------------------------------------------------- 1 fetch
def fetch(P, manifest, be, workers=32, log=print, **_):
    rows, bad = {}, 0
    for r in read_jsonl(manifest):
        if r.get("status") not in ("uploaded", "exists") or not r.get("object"): continue
        if not (isinstance(r.get("sha256"), str) and SHA_RE.match(r["sha256"])): bad += 1; continue   # the sha becomes a file name: hex only
        rows.setdefault(r["sha256"], r)
    os.makedirs(P.objects, exist_ok=True)
    todo = [r for s, r in rows.items() if not os.path.exists(os.path.join(P.objects, s))]
    def get(r):
        try: be.download(r["object"], os.path.join(P.objects, r["sha256"])); return None
        except Exception as e: return type(e).__name__
    errs = [e for e in C.run_bounded(todo, get, workers) if e]
    # Only objects that are on disk are handed to route. A failed download must not reach the router: it would be recorded as
    # object_missing, route.jsonl would call it done, and a re-run could never route it.
    with open(P.route_manifest, "w") as f:
        for s, r in rows.items():
            if os.path.exists(os.path.join(P.objects, s)): f.write(json.dumps({"sha256": s, "kind": r.get("kind", "unknown")}) + "\n")
    if errs or bad: log(f"fetch: WARNING {len(errs)} downloads failed, {bad} manifest rows with a bad sha256: re-run the same command to retry")
    log(f"fetch: {len(rows)} objects listed, {len(todo) - len(errs)} downloaded now, {len(errs)} failed")
    return {"listed": len(rows), "downloaded": len(todo) - len(errs), "failed": len(errs), "bad_sha": bad}


# ---------------------------------------------------------------- 2 route
def route(P, router=None, workers=6, log=print, **_):
    if router is None:
        from classifier.ingest import format_router; router = format_router.run
    want = {r["sha256"] for r in read_jsonl(P.route_manifest)}
    have = {r.get("sha256") for r in read_jsonl(P.route_jsonl)}
    if want - have: router(P.route_manifest, P.objects, P.routed, workers)
    rows = read_jsonl(P.route_jsonl)
    q = collections.Counter(r["quarantine"]["reason"] for r in rows if r.get("quarantine"))
    log(f"route: {len(rows)} objects, {sum(q.values())} quarantined, {len(C.page_ids(P.pages))} pages")
    return {"objects": len(rows), "quarantined": dict(q), "pages": len(C.page_ids(P.pages))}


# ---------------------------------------------------------------- 3 titles
def _title_row(pid, region, be, path, retries=3, sleep=time.sleep):
    err = "unknown"
    try: png = v3_readers.shrink(open(path, "rb").read())
    except Exception as e: return {"id": pid, "error": "render " + str(e)[:80]}
    _, codes = catalogue()
    for k in range(retries):
        try:
            j = C.parse_json_obj(be.title_call(region, png)); code = j.get("form_code", "")
            return {"id": pid, "region": region, "form_code": code if code in codes else "INVALID:" + str(code)[:40], "printed_title": str(j.get("printed_title", ""))[:120]}
        except Exception as e: err = str(e)[:160]; sleep(2 * (k + 1))
    return {"id": pid, "region": region, "error": err}


def titles(P, be, regions=("asia-south1", "asia-southeast1"), workers_per_region=16, guard=None, log=print, sleep=time.sleep, **_):
    pages = C.page_ids(P.pages); regions = list(regions); passes = 0
    for passes in range(1, C.MAX_PASSES + 1):
        done = ok_ids(P.titles); todo = sorted(i for i in pages if i not in done)
        if not todo: passes -= 1; break
        by_region = {r: [i for i in todo if C.region_of(i, regions) == r] for r in regions}
        log(f"titles pass {passes}: {len(todo)} pages, " + ", ".join(f"{r}={len(v)}" for r, v in by_region.items()))
        # one worker pool per region; the region split is by id hash so a page is only ever sent to one region
        import threading
        with JsonlWriter(P.titles) as w:
            def run_region(r):
                for row in C.run_bounded(by_region[r], lambda i: _title_row(i, r, be, pages[i], sleep=sleep), workers_per_region, guard): w.write(row)
            ts = [threading.Thread(target=run_region, args=(r,)) for r in regions]
            for t in ts: t.start()
            for t in ts: t.join()
    missing = sorted(set(pages) - ok_ids(P.titles))
    log(f"titles: {len(pages) - len(missing)}/{len(pages)} read, {len(missing)} still missing (go to the panel untitled)")
    return {"pages": len(pages), "read": len(pages) - len(missing), "missing": len(missing), "passes": passes}


def title_rows(P):
    """Latest good title row per id."""
    return {r["id"]: r for r in read_jsonl(P.titles) if "error" not in r}


# ---------------------------------------------------------------- 4 tier
def tier(P, log=print, **_):
    tm = title_map.load_title_map(hospital=P.hospital); tr = title_rows(P); pages = C.page_ids(P.pages)
    n1 = n2 = 0
    with open(P.tier1, "w") as t1, open(P.tier2, "w") as t2:
        for i in sorted(pages):
            r = tr.get(i); f = tm.get(title_map.norm(r.get("printed_title"))) if r else None
            if f and f != "NOT_A_FORM_TITLE": t1.write(json.dumps({"id": i, "form_code": f, "printed_title": r.get("printed_title")}) + "\n"); n1 += 1
            else: t2.write(i + "\n"); n2 += 1       # no title read (error / missing) also goes to the panel
    log(f"tier: tier1 {n1}, tier2 {n2}")
    return {"tier1": n1, "tier2": n2}


# ---------------------------------------------------------------- 5/6 model passes
def _model_row(i, model, call, jpeg, retries=3, sleep=time.sleep):
    system, _ = catalogue(); _, codes = catalogue()
    try: b = jpeg(i)
    except Exception as e: return {"id": i, "error": "render " + str(e)[:80]}
    err = "unknown"
    for k in range(retries):
        try:
            c = C.parse_json_obj(call(b, system, USER)).get("form_code", "")
            if not isinstance(c, str): raise ValueError("form_code not a string")
            return {"id": i, "form_code": c if c in codes else "INVALID:" + c[:40]}
        except Exception as e: err = str(e)[:120]; sleep(3 * (k + 1))
    return {"id": i, "error": err}


def run_models(P, models, ids, be, concurrency=32, guard=None, log=print, sleep=time.sleep, jpeg=None, **_):
    """All (model, page) tasks share ONE budget of `concurrency` in-flight calls. Error rows are retried (<= MAX_PASSES passes)."""
    pages = C.page_ids(P.pages); jpeg = jpeg or (lambda i: C.jpeg_for_model(pages[i]))
    calls = {m: be.model_caller(m, "classify") for m in models}
    os.makedirs(P.panel_dir, exist_ok=True); ids = [i for i in ids if i in pages]
    writers = {m: JsonlWriter(P.model_out(m)) for m in models}
    try:
        for n in range(1, C.MAX_PASSES + 1):
            done = {m: ok_ids(P.model_out(m)) for m in models}
            tasks = [(m, i) for i in ids for m in models if i not in done[m]]    # page-major: a page's models run together
            if not tasks: break
            log(f"model pass {n}: {len(tasks)} calls over {len(models)} models")
            for m, row in C.run_bounded(tasks, lambda t: (t[0], _model_row(t[1], t[0], calls[t[0]], jpeg, sleep=sleep)), concurrency, guard): writers[m].write(row)
    finally:
        for w in writers.values(): w.close()
    return {m: len(ids) - len(ok_ids(P.model_out(m)) & set(ids)) for m in models}   # still missing per model


def read_ids(path):
    return [l.strip() for l in open(path) if l.strip()] if os.path.exists(path) else []


def panel(P, be, concurrency=32, guard=None, log=print, **kw):
    miss = run_models(P, C.CHEAP, read_ids(P.tier2), be, concurrency, guard, log, **kw)
    log(f"panel: cheap models still missing {sum(miss.values())} page-votes"); return {"missing_votes": miss}


def votes(P, models):
    return {m: {r["id"]: r.get("form_code") for r in read_jsonl(P.model_out(m)) if "error" not in r and r.get("form_code")} for m in models}


def top(V, models, i):
    """Plurality over VALID votes; share = votes / len(models) (an error row is no vote but still in the denominator)."""
    c = collections.Counter(V[m][i] for m in models if V[m].get(i) and not V[m][i].startswith("INVALID"))
    if not c: return None, 0.0
    t, k = c.most_common(1)[0]; return t, k / len(models)


def escalate(P, be, concurrency=32, guard=None, log=print, **kw):
    V = votes(P, C.CHEAP); t2 = read_ids(P.tier2)
    esc = [i for i in t2 if top(V, C.CHEAP, i)[1] < C.CHEAP_AGREE]     # all-error pages escalate too (share 0)
    open(P.escalate_ids, "w").write("\n".join(esc) + ("\n" if esc else ""))
    log(f"escalate: {len(esc)} of {len(t2)} tier-2 pages")
    miss = run_models(P, C.ESCALATE, esc, be, concurrency, guard, log, **kw)
    return {"escalated": len(esc), "missing_votes": miss}


# ---------------------------------------------------------------- 7 assemble
FALLBACK_MIN_VOTES = 5     # fewer valid votes than this (of 9) and a page is `unresolved`, not guessed
def assemble(P, log=print, routed_info=None, stage_info=None, **_):
    pages = C.page_ids(P.pages); how = collections.Counter(); rows = []
    for r in read_jsonl(P.tier1): rows.append((r["id"], r["form_code"], "title_rule", 1.0))
    V = votes(P, C.CHEAP + C.ESCALATE); allm = C.CHEAP + C.ESCALATE
    for i in read_ids(P.tier2):
        t, s = top(V, C.CHEAP, i)
        if s >= C.CHEAP_AGREE: rows.append((i, t, "panel_cheap", s)); continue
        t2, s2 = top(V, allm, i)
        if t2 is not None and s2 >= C.FULL_AGREE: rows.append((i, t2, "panel_full", s2)); continue
        o = V["opus"].get(i)
        if o and not o.startswith("INVALID"): rows.append((i, o, "opus_vote", s2))
        elif (t2 or t) and sum(1 for m in allm if V[m].get(i) and not V[m][i].startswith("INVALID")) >= FALLBACK_MIN_VOTES:
            rows.append((i, t2 or t, "panel_fallback", s2))       # Opus has no valid vote: plurality of a real majority of the 9, labelled as such
        else: rows.append((i, None, "unresolved", 0.0))
    rows.sort()
    with open(P.final, "w") as f:
        for i, code, d, a in rows:
            sha, idx = C.split_id(i)
            f.write(json.dumps({"id": i, "sha256": sha, "page": idx, "form_code": code, "decided_by": d, "agreement": round(a, 3)}) + "\n"); how[d] += 1
    labelled = {r[0] for r in rows if r[1]}      # unresolved rows (null form_code) are not labels
    rep = {"pages": len(pages), "labelled": len(labelled), "unlabelled": len(set(pages) - labelled), "decided_by": dict(how),
           "form_codes": len({r[1] for r in rows if r[1]}), "stages": stage_info or {}}
    json.dump(rep, open(P.report, "w"), indent=1)
    log(f"assemble: {len(rows)}/{len(pages)} pages labelled {dict(how)}")
    return rep


# ---------------------------------------------------------------- 8 novelty
LETTERHEAD = "NOT_A_FORM_TITLE"
LETTER_RE = re.compile(r"\bHOSPITALS?\b|\bHEALTH ?CARE\b|\bPVT\b|\bLTD\b|\bLIMITED\b|\bCLINICS?\b|WWW\.|\.COM\b|\.IN\b")
def looks_like_letterhead(t):
    """A new hospital's letterhead is not in the title map and sits on every page. Short titles naming a hospital/company are skipped."""
    return bool(LETTER_RE.search(t)) and len(t.split()) <= 6


def unknown_titles(P, min_pages=2, min_len=10):
    tm = title_map.load_title_map(hospital=P.hospital); groups = collections.defaultdict(list); codes = collections.defaultdict(collections.Counter)
    for i, r in sorted(title_rows(P).items()):
        t = title_map.norm(r.get("printed_title"))
        if not t or t in tm or looks_like_letterhead(t): continue   # known form, mapped letterhead, or letterhead-shaped
        groups[t].append(i); codes[t][r.get("form_code", "")] += 1
    return {t: (g, dict(codes[t])) for t, g in groups.items() if len(g) >= min_pages and len(t) >= min_len}


def novelty(P, be, workers=8, log=print, small=None, **_):
    from classifier.novelty import propose
    groups = unknown_titles(P); pages = C.page_ids(P.pages)
    done = {r.get("raw_title") for r in read_jsonl(P.proposals) if "error" not in r and r.get("decision") != "error"}
    todo = [t for t in sorted(groups, key=lambda t: -len(groups[t][0])) if t not in done]
    if not todo: log(f"novelty: {len(groups)} unknown titles, none to do"); return {"unknown_titles": len(groups), "proposed": 0}
    client = be.proposal_client(); rows = propose.load_rows(); usage = []
    small = small or (lambda i: (C.jpeg_for_model(pages[i]), "jpeg"))
    def one(t):
        ids, codes = groups[t]
        try:
            p, u = propose.propose(client, [small(i) for i in ids[:4]], codes, rows)
            if p.get("decision") == "error": return {"raw_title": t, "title": t, "n_pages": len(ids), "error": str(p.get("reason"))[:200]}
            usage.append(u)
            return {**{k: v for k, v in propose.proposal_row(t, len(ids), p).items() if k != "cluster"}, "raw_title": t, "n_pages": len(ids)}
        except Exception as e: return {"raw_title": t, "title": t, "n_pages": len(ids), "error": repr(e)[:200]}
    n = bad = 0
    with JsonlWriter(P.proposals) as w:         # never touches taxonomy/form_catalogue.csv; catalogue_v13.py stays the merge tool
        for r in C.run_bounded(todo, one, workers): w.write(r); n += 1; bad += "error" in r
    cost = propose.cost(usage) if usage else {"usd": 0}
    log(f"novelty: {len(groups)} unknown titles, {n} asked, {bad} errors, ${cost['usd']}")
    return {"unknown_titles": len(groups), "proposed": n - bad, "errors": bad, "usd": cost["usd"]}


# ---------------------------------------------------------------- 9 key
def key_sample(final_rows, n=200, seed=7):
    """Stratified random sample: half title_rule, the other half over the remaining decided_by strata in proportion (>=1 each)."""
    rnd = random.Random(seed); by = collections.defaultdict(list)
    for r in final_rows:
        if r.get("form_code"): by[r["decided_by"]].append(r["id"])
    out = {}
    tr = sorted(by.pop("title_rule", [])); k = min(len(tr), n // 2 if by else n); out.update({i: "title_rule" for i in rnd.sample(tr, k)})
    rest = n - k; tot = sum(len(v) for v in by.values())
    for d in sorted(by):
        q = min(len(by[d]), max(1, round(rest * len(by[d]) / tot))) if tot else 0
        out.update({i: d for i in rnd.sample(sorted(by[d]), q)})
    while len(out) > n:                          # the per-stratum minimum of 1 can overshoot n: trim the biggest stratum
        c = collections.Counter(out.values()); d = max(sorted(c), key=lambda k: c[k])
        out.pop(rnd.choice(sorted(i for i, s in out.items() if s == d)))
    return out


def key(P, be, n=200, concurrency=8, guard=None, log=print, sleep=time.sleep, jpeg=None, **_):
    final = read_jsonl(P.final); sample = key_sample(final, n); pages = C.page_ids(P.pages)
    jpeg = jpeg or (lambda i: C.jpeg_for_model(pages[i])); out = os.path.join(P.key_dir, "key_opus.jsonl"); os.makedirs(P.key_dir, exist_ok=True)
    call = be.model_caller("opus", "classify")      # blind: the same catalogue prompt, no panel or title hints
    with JsonlWriter(out) as w:
        for _ in range(C.MAX_PASSES):
            todo = [i for i in sorted(sample) if i not in ok_ids(out)]
            if not todo: break
            for r in C.run_bounded(todo, lambda i: _model_row(i, "opus", call, jpeg, sleep=sleep), concurrency, guard): w.write(r)
    opus = {r["id"]: r["form_code"] for r in read_jsonl(out) if "error" not in r}
    lab = {r["id"]: r["form_code"] for r in final}; per = collections.defaultdict(lambda: [0, 0])
    for i, d in sample.items():
        if i in opus: per[d][1] += 1; per[d][0] += opus[i] == lab[i]
    res = {}
    for d, (k, m) in sorted(per.items()):
        lo, hi = C.wilson(k, m)
        res[d] = {"correct": k, "n": m, "accuracy": round(k / m, 4) if m else None, "ci95": [lo, hi], "independent": d not in ("panel_full", "opus_vote", "panel_fallback")}
    json.dump({"sample": len(sample), "labelled_by_key": len(opus), "by_decided_by": res}, open(P.key_score, "w"), indent=1)
    log(f"key: {len(opus)}/{len(sample)} labelled; " + "; ".join(f"{d} {v['correct']}/{v['n']}" for d, v in res.items()))
    return res
