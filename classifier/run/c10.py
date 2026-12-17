"""MedGemma Classifier 10 as the first-pass page classifier (cascade): C10 answers when its confidence clears the per-code threshold, otherwise (UNSURE, backend error, timeout,
unparsed reply) the existing pipeline decides that page. Nothing here reads patient data beyond the page image it is handed; nothing is written to Modal except by the deployed mrd-* app.

Pieces: Thresholds (per-code confidence cut from the calibration split; same rule as medgemma/cycle/c10_score.apply), label_conf (confidence of the form_code token sequence),
ModalC10 (batched call to the deployed mrd-medgemma app, bounded concurrency, per-batch timeout), cascade() (page ids -> rows with backend_used / medgemma_code / medgemma_conf / fallback_reason)."""
import collections, concurrent.futures as cf, hashlib, io, json, math, os, re, time

MIN_N = 25                       # same as cycle/c10_score.MIN_N: a code needs this many calibration answers to get its own threshold
MAX_GPUS = 8                     # Modal is shared (ledger 16 Dec): never more than 8 concurrent GPU containers for bulk work
FALLBACK = {"unsure_model": "the model itself answered UNSURE", "unsure_threshold": "confidence below the code's threshold", "unparsed": "reply was not valid JSON / no form_code",
            "no_confidence": "no token log-probs for the form_code", "unknown_code": "form_code is not in the catalogue enum"}


class Thresholds:
    """thresholds.json written by cycle.c10_score.fit: {groups: {code|T|U: thr}, counts, global_thr, metric, target}. Rule (identical to c10_score.apply): group = the predicted code when the
    calibration split had >= MIN_N answers of it, else T (title_text present) / U (no title); threshold = groups[group], else global_thr. confidence >= threshold answers; otherwise UNSURE."""
    def __init__(self, d, digest=""):
        self.groups, self.counts, self.global_thr = d["groups"], d["counts"], float(d["global_thr"]); self.metric, self.target, self.digest = d.get("metric", "conf_seq"), d.get("target"), digest
        if self.metric != "conf_seq": raise ValueError(f"unsupported confidence metric {self.metric!r}")
    @classmethod
    def load(cls, path):
        raw = open(path, "rb").read(); return cls(json.loads(raw), hashlib.sha256(raw).hexdigest()[:12])
    def group(self, code, title_text): return code if self.counts.get(code, 0) >= MIN_N else ("T" if title_text else "U")
    def threshold(self, code, title_text): return float(self.groups.get(self.group(code, title_text), self.global_thr))
    def decide(self, code, conf, title_text=None):
        """-> (code or "UNSURE", reason or None)"""
        if code in (None, ""): return "UNSURE", "unparsed"
        if code == "UNSURE": return "UNSURE", "unsure_model"
        if conf is None: return "UNSURE", "no_confidence"
        return (code, None) if conf >= self.threshold(code, title_text) else ("UNSURE", "unsure_threshold")


def label_conf(text, tok_lps):
    """reply text + [[token, logprob, {alt: lp}]] -> exp(sum of the form_code value tokens' logprobs), or None when the value cannot be located (same as cycle.calibrate.label_conf)."""
    if not tok_lps: return None
    pos, toks = 0, []
    for t in tok_lps: toks.append((pos, pos + len(t[0] or ""))); pos += len(t[0] or "")
    full = "".join(t[0] or "" for t in tok_lps); k = full.find('"form_code"')
    if k < 0: return None
    a = full.find('"', full.find(":", k) + 1)
    if a < 0: return None
    b = full.find('"', a + 1)
    if b < 0: return None
    idx = [n for n, (s, e) in enumerate(toks) if e > a + 1 and s < b and (tok_lps[n][0] or "").strip('"') != "" and tok_lps[n][1] is not None]
    if not idx: return None
    return math.exp(sum(tok_lps[n][1] for n in idx))


def parse_reply(text):
    """JSON object from the model reply (tolerates a code fence / leading text) or None."""
    try:
        j = json.loads(text); return j if isinstance(j, dict) else None
    except (TypeError, ValueError): pass
    m = re.search(r"\{.*\}", text or "", re.S)
    try: j = json.loads(m.group(0)) if m else None
    except ValueError: return None
    return j if isinstance(j, dict) else None


def system_prompt(path):
    return open(path, encoding="utf-8").read()


def schema_for(system):
    codes = re.search(r"Valid form_code values[^:]*:\s*(.+?)\.\s*$", system, re.S).group(1).split(",")
    return {"type": "object", "required": ["form_code", "blank", "title_text"], "additionalProperties": False,
            "properties": {"form_code": {"enum": codes}, "blank": {"type": "boolean"}, "title_text": {"type": ["string", "null"]}}}, codes


def page_jpeg(path, quality=92):
    """Bytes of the page as JPEG (the model was trained on JPEG renders); a .jpg is sent as is."""
    if path.lower().endswith((".jpg", ".jpeg")): return open(path, "rb").read()
    from PIL import Image
    buf = io.BytesIO(); Image.open(path).convert("RGB").save(buf, "JPEG", quality=quality); return buf.getvalue()


class ModalC10:
    """Batched calls to the deployed Modal app (mrd-medgemma, class Reader<GPU>, key = model dir on the mrd volume, e.g. ft/26b-c10). classify(items) -> {id: result} where result is
    {"text", "tok_lps", "finish"} or {"error": "<type>"} for every page of a batch that failed / timed out. At most `concurrency` (<= 8) batches in flight. The Modal class scales to zero by itself."""
    def __init__(self, key, system, gpu="A100", app="mrd-medgemma", batch=32, concurrency=4, timeout_s=900, max_tokens=400, reader=None, log=print):
        if not str(app).startswith("mrd-"): raise ValueError(f"refusing app {app!r}: only mrd-* apps are ours on the shared Modal workspace")
        self.key, self.system, self.gpu, self.app, self.batch, self.timeout_s, self.max_tokens, self.log = key, system, gpu, app, int(batch), float(timeout_s), int(max_tokens), log
        self.concurrency = max(1, min(int(concurrency), MAX_GPUS)); self.schema, _ = schema_for(system); self._reader = reader; self.stats = {"batches": 0, "failed_batches": 0, "gpu_s": 0.0, "wall_s": 0.0}
    def reader(self):
        if self._reader is None:
            import modal
            self._reader = modal.Cls.from_name(self.app, {"L40S": "ReaderL40S", "A10G": "ReaderA10G", "A100": "ReaderA100"}[self.gpu])(key=self.key)
        return self._reader
    def _one(self, chunk):
        items = [dict(id=i, system=self.system, user="Process this page.", jpegs=[b]) for i, b in chunk]
        rb = self.reader().run_batch; kw = dict(max_tokens=self.max_tokens, loop_guard=True, guided_json=self.schema, logprobs=5)
        if not hasattr(rb, "spawn"): return rb.remote(items, **kw)
        fc = rb.spawn(items, **kw)
        try: return fc.get(timeout=self.timeout_s)
        except TimeoutError:
            try: fc.cancel()
            except Exception: pass
            raise
    def classify(self, items):
        """items = [(page_id, jpeg_bytes)]"""
        out, t0 = {}, time.time(); chunks = [items[s:s + self.batch] for s in range(0, len(items), self.batch)]
        ex = cf.ThreadPoolExecutor(self.concurrency)
        try:
            futs = {ex.submit(self._one, c): c for c in chunks}; done = 0
            try:
                for f in cf.as_completed(futs, timeout=self.timeout_s * max(1, math.ceil(len(chunks) / self.concurrency))):
                    c = futs[f]; self.stats["batches"] += 1
                    try:
                        r = f.result(); self.stats["gpu_s"] += float(r.get("wall_s") or 0); got = {x["id"]: x for x in r["results"]}
                        for i, _ in c: out[i] = got.get(i) or {"error": "missing_in_batch"}
                    except Exception as e:
                        self.stats["failed_batches"] += 1
                        for i, _ in c: out[i] = {"error": type(e).__name__}
                    done += len(c); self.log(f"c10: {done}/{len(items)}")
            except cf.TimeoutError:
                pass
            for f, c in futs.items():
                if not f.done():
                    f.cancel(); self.stats["failed_batches"] += 1
                    for i, _ in c: out.setdefault(i, {"error": "TimeoutError"})
        finally: ex.shutdown(wait=False, cancel_futures=True)
        self.stats["wall_s"] += time.time() - t0
        return out


def to_row(pid, res, thr):
    """one backend result -> cascade row. backend_used = medgemma_c10 only when the page is decided by C10."""
    row = {"id": pid, "medgemma_code": None, "medgemma_conf": None, "title_text": None, "blank": None, "form_code": None, "backend_used": "pipeline", "fallback_reason": None}
    if res.get("error"):
        row["fallback_reason"] = ("timeout" if res["error"] in ("TimeoutError", "Timeout") else "backend_error:" + str(res["error"])[:40]); return row
    j = parse_reply(res.get("text")) or {}
    code = j.get("form_code"); conf = label_conf(res.get("text") or "", res.get("tok_lps"))
    row.update(medgemma_code=code, medgemma_conf=None if conf is None else round(conf, 6), title_text=j.get("title_text"), blank=j.get("blank"))
    dec, why = thr.decide(code, conf, j.get("title_text"))
    row["margin"] = round(conf / max(thr.threshold(code, j.get("title_text")), 1e-9), 4) if (conf is not None and code not in (None, "", "UNSURE")) else -1.0      # confidence relative to the code's own cut; -1 = no usable answer (ranked first for Opus)
    if dec != "UNSURE": row.update(form_code=dec, backend_used="medgemma_c10")
    else: row["fallback_reason"] = why
    return row


def cascade(pages, backend, thr, cache_path=None, log=print):
    """pages = {id: image path}. -> {id: row}. Rows of earlier runs (cache_path, successful C10 answers only) are reused; errors are retried on the next run."""
    rows, cache = {}, {}
    if cache_path and os.path.isfile(cache_path):
        for l in open(cache_path):
            try: r = json.loads(l)
            except ValueError: continue
            if r.get("id") in pages and r.get("threshold_digest") == thr.digest and not str(r.get("fallback_reason") or "").startswith(("backend_error", "timeout")): cache[r["id"]] = r
    todo = [i for i in sorted(pages) if i not in cache]; items = []
    for i in todo:
        try: items.append((i, page_jpeg(pages[i])))
        except Exception as e: rows[i] = to_row(i, {"error": "ImageError"}, thr)
    results = backend.classify(items) if items else {}
    for i, _ in items: rows[i] = to_row(i, results.get(i) or {"error": "missing_result"}, thr)
    for r in rows.values(): r["threshold_digest"] = thr.digest
    rows.update(cache)
    if cache_path:
        os.makedirs(os.path.dirname(os.path.abspath(cache_path)), exist_ok=True); tmp = cache_path + ".tmp"
        with open(tmp, "w") as f:
            for i in sorted(rows): f.write(json.dumps(rows[i], ensure_ascii=False) + "\n")
        os.replace(tmp, cache_path)
    return rows


def summarize(rows, backend=None, thr=None):
    n = len(rows); by = collections.Counter(r["backend_used"] for r in rows.values()); why = collections.Counter(r["fallback_reason"] for r in rows.values() if r["fallback_reason"])
    s = {"pages": n, "decided_by_opus": by.get("opus_blind", 0), "kept_lowconf_medgemma": by.get("medgemma_c10_lowconf", 0), "unresolved": by.get("unresolved", 0), "decided_by_medgemma": by.get("medgemma_c10", 0), "fell_back_to_pipeline": by.get("pipeline", 0), "fallback_share": round(sum(1 for r in rows.values() if r["fallback_reason"]) / n, 4) if n else None,
         "fallback_reasons": dict(why), "threshold_digest": thr.digest if thr else None, "threshold_target": thr.target if thr else None}
    if backend is not None: s["modal"] = {k: round(v, 2) if isinstance(v, float) else v for k, v in backend.stats.items()}
    return s


_CAT_CODES = None
def catalogue_codes():
    """Form codes Opus may answer with (taxonomy/form_catalogue.csv, the same list its prompt shows); anything else is treated as opus_unsure."""
    global _CAT_CODES
    if _CAT_CODES is None:
        import csv
        from .opus_blind import CAT
        _CAT_CODES = frozenset(r["form_code"] for r in csv.DictReader(open(CAT, encoding="utf-8")))
    return _CAT_CODES


def apply_opus(rows, pages, opus, max_share=0.05, cache_path=None):
    """Fallback = Opus blind (no pipeline, no Sonnet). Pages C10 handed back (backend_used == "pipeline" so far) are sorted lowest confidence first; at most floor(max_share * n) of them go to Opus.
    Result per page: Opus answered -> backend_used opus_blind; Opus UNSURE / error, or past the cap -> C10's own raw code kept (backend_used medgemma_c10_lowconf) when it is a real code, else form_code None (unresolved -> review).
    Opus answers are cached (cache_path, successes only) so a rerun never pays twice."""
    cache = {}
    if cache_path and os.path.isfile(cache_path):
        for l in open(cache_path):
            try: r = json.loads(l)
            except ValueError: continue
            cache[r["id"]] = r["res"]
    cand = sorted((i for i, r in rows.items() if r["backend_used"] == "pipeline"), key=lambda i: (rows[i].get("margin", -1.0 if rows[i]["medgemma_conf"] is None else rows[i]["medgemma_conf"]), rows[i]["medgemma_conf"] or 0.0))
    room = int(max_share * len(rows) + 1e-9); sel = cand[:room]; over = set(cand[room:])
    todo = []
    for i in sel:
        if i not in cache:
            try: todo.append((i, page_jpeg(pages[i])))
            except Exception: cache[i] = {"error": "ImageError"}
    if todo:
        got = opus.classify(todo); cache.update(got)
        if cache_path:
            with open(cache_path, "a") as f:
                for i, res in got.items():
                    if not res.get("error"): f.write(json.dumps({"id": i, "res": res}) + "\n")
    for i in cand:
        r = rows[i]; res = cache.get(i) if i in sel else None; code = (res or {}).get("form_code")
        if res and not res.get("error") and code not in (None, "", "UNSURE") and code in catalogue_codes(): r.update(form_code=code, backend_used="opus_blind"); continue
        raw = r["medgemma_code"]
        why = "opus_cap" if i in over else ("opus_error:" + str(res.get("error"))[:30] if res and res.get("error") else ("opus_unsure" if res else "opus_cap"))
        r["fallback_reason"] = f"{r['fallback_reason']}>{why}"
        if raw not in (None, "", "UNSURE"): r.update(form_code=raw, backend_used="medgemma_c10_lowconf")
        else: r.update(form_code=None, backend_used="unresolved")
    return rows
