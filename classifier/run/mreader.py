"""MedGemma reader as the primary READ backend (the read-stage twin of c10.py): the deployed Modal reader (mrd-medgemma, adapter key from the routing, default ft/26b-readerA) reads EVERY readable
page; Opus reads only the pages MedGemma is unsure of, at most floor(5% of the run's pages), lowest confidence first. No Sonnet anywhere, no pipeline text in any Opus request.

Pieces: ReadThresholds (per-page-type cut on the page confidence), page_type_of, page confidence (exp of the mean token log-prob), ModalReader (batched Modal calls, bounded concurrency, per-batch
timeout, runaway flag), OpusRead (image-only Bedrock request), read_cascade() (pages -> one row per page with read_backend / medgemma_conf / read_fallback_reason / decided_by),
summarize(). Nothing here writes to Modal except through the deployed mrd-* app; page images are only sent to Modal (MedGemma) and Bedrock (Opus), both approved."""
import collections, concurrent.futures as cf, hashlib, io, json, math, os, re, time

MAX_GPUS = 8                              # Modal is shared: <= 8 containers for bulk work (ledger 16 Dec)
PAGE_TYPES = ("printed_filled", "outside_reports", "tables", "handwritten", "kannada", "poor_scans")
OUTSIDE_CLASSES = {"LAB_REPORT", "RADIOLOGY_REPORT", "DIAGNOSTIC_REPORT"}
MAX_SIDE, JPEG_Q = 1600, 85               # the render the readers were benchmarked on (classifier.ocr.common.page_jpeg)
KN = re.compile("[\u0c80-\u0cff]")
FALLBACK = {"backend_error": "Modal batch failed", "timeout": "Modal batch timed out", "empty": "MedGemma text is empty", "runaway": "runaway / repetition-loop guard fired",
            "no_confidence": "no token log-probs", "below_threshold": "page confidence below the page type's threshold"}
TRANSCRIBE_PROMPT = None                  # filled lazily from classifier.ocr.engines (the exact prompt Reader A was trained and scored with)


def transcribe_prompt():
    global TRANSCRIBE_PROMPT
    if TRANSCRIBE_PROMPT is None:
        from classifier.ocr.engines import TRANSCRIBE_PROMPT as T
        TRANSCRIBE_PROMPT = T
    return TRANSCRIBE_PROMPT


_LG = None
def loopguard():
    """medgemma/loopguard.py (pure python; the Modal app imports the same file). Loaded by path: medgemma/ is not a package. The deployed app predates its runaway_guard flag, so the flag is computed here on the returned text."""
    global _LG
    if _LG is None:
        import importlib.util
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "medgemma", "loopguard.py"); spec = importlib.util.spec_from_file_location("mrd_loopguard", p)
        _LG = importlib.util.module_from_spec(spec); spec.loader.exec_module(_LG)
    return _LG


def page_conf(tok_lps):
    """[[token, logprob, {...}]] -> exp(mean token log-prob) in (0, 1]; None without usable log-probs."""
    lps = [t[1] for t in (tok_lps or []) if t and len(t) > 1 and t[1] is not None]
    return math.exp(sum(lps) / len(lps)) if lps else None


def kannada_share(text):
    letters = [c for c in text or "" if c.isalpha()]
    return sum(1 for c in letters if KN.match(c)) / len(letters) if letters else 0.0


def page_type_of(form_code=None, text="", hint=None):
    """Page type for the threshold lookup. An explicit hint (bake-off stratum, a human tag) wins; else Kannada script in MedGemma's own text, handwritten label, outside-report class, table-shaped text,
    else printed_filled. poor_scans cannot be seen from the text: it only comes from a hint."""
    if hint in PAGE_TYPES: return hint
    if kannada_share(text) >= 0.10: return "kannada"
    from classifier.readextract import router
    if router.label_hints(form_code).get("handwritten"): return "handwritten"
    if router.resolve_class(form_code) in OUTSIDE_CLASSES: return "outside_reports"
    lines = [l for l in (text or "").split("\n") if l.strip()]
    if len(lines) >= 6 and sum(1 for l in lines if l.count(" | ") >= 2) / len(lines) >= 0.4: return "tables"
    return "printed_filled"


class ReadThresholds:
    """mrd-read-thresholds-<adapter>.json: {adapter, metric: "exp_mean_logprob", target, types: {page_type: cut}, default: cut, counts, fit}. A page is confident when conf >= cut[page_type]
    (default for a type the file has no cut for). adapter, when the routing names one, must match: a threshold file fitted on another reader is refused."""
    def __init__(self, d, digest=""):
        self.types, self.default = {k: float(v) for k, v in (d.get("types") or {}).items()}, float(d["default"]); self.metric, self.target, self.adapter, self.digest = d.get("metric", "exp_mean_logprob"), d.get("target"), d.get("adapter"), digest
        if self.metric != "exp_mean_logprob": raise ValueError(f"unsupported read confidence metric {self.metric!r}")
        bad = [k for k in self.types if k not in PAGE_TYPES]
        if bad: raise ValueError(f"unknown page type(s) in thresholds: {bad}")
    @classmethod
    def load(cls, path, adapter=None):
        raw = open(path, "rb").read(); t = cls(json.loads(raw), hashlib.sha256(raw).hexdigest()[:12])
        if adapter and t.adapter and t.adapter != adapter: raise ValueError(f"thresholds {os.path.basename(path)} were fitted for adapter {t.adapter!r}, routing names {adapter!r}")
        return t
    def threshold(self, ptype): return self.types.get(ptype, self.default)


def unsure_reason(res, conf, ptype, thr):
    """one Modal result -> None when MedGemma's page stands, else the UNSURE reason (error / timeout / empty / runaway / no_confidence / below_threshold)."""
    if res.get("error"): return "timeout" if res["error"] in ("TimeoutError", "Timeout") else "backend_error:" + str(res["error"])[:40]
    if not (res.get("text") or "").strip(): return "empty"
    if res.get("runaway"): return "runaway:" + str(res["runaway"])[:20]
    if conf is None: return "no_confidence"
    return None if conf >= thr.threshold(ptype) else "below_threshold"


from .render import page_jpeg      # the same render the C10 classifier sends (training size)


class ModalReader:
    """Batched calls to the deployed Modal app (mrd-medgemma, class Reader<GPU>, key = model dir on the volume, e.g. ft/26b-readerA). read(items) -> {id: result}; result = {"text", "conf", "finish", "runaway",
    "out_tok"} or {"error": "<type>"} for each page of a batch that failed / timed out. <= `concurrency` (<= 8) batches in flight. The class scales to zero by itself."""
    def __init__(self, key, gpu="A100", app="mrd-medgemma", batch=16, concurrency=4, timeout_s=1200, max_tokens=5000, system=None, reader=None, expected_chars=None, loop_guard=True, log=print):
        if not str(app).startswith("mrd-"): raise ValueError(f"refusing app {app!r}: only mrd-* apps are ours on the shared Modal workspace")
        self.key, self.gpu, self.app, self.batch, self.timeout_s, self.max_tokens, self.log = key, gpu, app, int(batch), float(timeout_s), int(max_tokens), log
        self.system, self.expected_chars, self.loop_guard = system, expected_chars, bool(loop_guard); loopguard(); self.concurrency = max(1, min(int(concurrency), MAX_GPUS)); self._reader = reader; self.stats = {"batches": 0, "failed_batches": 0, "gpu_s": 0.0, "wall_s": 0.0}
    def reader(self):
        if self._reader is None:
            import modal
            self._reader = modal.Cls.from_name(self.app, {"L40S": "ReaderL40S", "A10G": "ReaderA10G", "A100": "ReaderA100"}[self.gpu])(key=self.key)
        return self._reader
    def _one(self, chunk):
        sysm = self.system or transcribe_prompt()
        items = [dict(id=i, system=sysm, user="Process this page.", jpegs=[b]) for i, b in chunk]
        rb = self.reader().run_batch; kw = dict(max_tokens=self.max_tokens, logprobs=1, loop_guard=self.loop_guard)      # loop_guard: the server retries a looping page once (sampled, repetition penalty 1.08)      # no runaway_guard / loop_guard on the server: the deployed app predates the former; the flag is set in read()
        if not hasattr(rb, "spawn"): return rb.remote(items, **kw)
        fc = rb.spawn(items, **kw)
        try: return fc.get(timeout=self.timeout_s)
        except TimeoutError:
            try: fc.cancel()
            except Exception: pass
            raise
    def runaway_of(self, x):
        """loopguard.runaway on the returned text. 'too_long' is only judged against a real expected length (the caller's expected_chars): the library default (1500 chars) would flag long legitimate Kannada / table pages."""
        why = loopguard().runaway(x.get("text") or "", x.get("finish"), self.expected_chars)
        return None if (why == "too_long" and not self.expected_chars) else why
    def read(self, items):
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
                        for i, _ in c:
                            x = got.get(i); out[i] = {"error": "missing_in_batch"} if x is None else {"text": x.get("text") or "", "conf": page_conf(x.get("tok_lps")), "finish": x.get("finish"), "runaway": x.get("runaway") or self.runaway_of(x), "out_tok": x.get("out_tok")}
                    except Exception as e:
                        self.stats["failed_batches"] += 1
                        for i, _ in c: out[i] = {"error": type(e).__name__}
                    done += len(c); self.log(f"mread: {done}/{len(items)}")
            except cf.TimeoutError:
                pass
            for f, c in futs.items():
                if not f.done():
                    f.cancel(); self.stats["failed_batches"] += 1
                    for i, _ in c: out.setdefault(i, {"error": "TimeoutError"})
        finally: ex.shutdown(wait=False, cancel_futures=True)
        self.stats["wall_s"] += time.time() - t0
        return out


# ---- Opus: image only. Request = TRANSCRIBE prompt + the page image. Nothing MedGemma or the pipeline produced is in it.
OPUS_MODEL = "global.anthropic.claude-opus-5-5"
USER_TEXT = "Process this page."
OPUS_PRICE = (5.0, 25.0)       # USD per 1M tokens in / out (classifier.ocr.score.PRICES, unverified list price)


def build_opus_request(jpeg, system=None):
    return dict(modelId=OPUS_MODEL, system=[{"text": system or transcribe_prompt()}], messages=[{"role": "user", "content": [{"image": {"format": "jpeg", "source": {"bytes": jpeg}}}, {"text": USER_TEXT}]}],
                inferenceConfig={"maxTokens": 8000})


class OpusRead:
    """read([(id, jpeg)]) -> {id: {"text", "in_tok", "out_tok", "usd"} | {"error": type}}. client = a bedrock-runtime client (default: profile $MREAD_OPUS_PROFILE or "bedrock", us-west-2).
    before_call() runs before every paid call (the run ledger gate; raises past the cap -> that page gets {"error": "Capped"}). fields=True: a second image-only call asks for the fields JSON and the
    page only counts as read when it parses (else {"error": "fields_unparsed"})."""
    def __init__(self, client=None, before_call=None, workers=8, fields_prompt=None):
        self._client, self.before, self.workers, self.fields_prompt, self.calls = client, before_call, workers, fields_prompt, 0
    def client(self):
        if self._client is None:
            from botocore.config import Config
            from classifier import aws_federation as AF      # profile mode: boto3.Session(profile); oidc mode (Cloud Run): the keyless GCP->AWS federation (no keys in the image)
            region = os.environ.get("MREAD_OPUS_REGION") or ("ap-south-1" if AF.mode() == "oidc" else "us-west-2")
            self._client = AF.session(profile_name=os.environ.get("MREAD_OPUS_PROFILE", "bedrock"), region_name=region).client("bedrock-runtime", config=Config(read_timeout=180, retries=dict(max_attempts=4, mode="adaptive")))
        return self._client
    def _call(self, jpg, system):
        if self.before: self.before()
        self.calls += 1
        r = self.client().converse(**build_opus_request(jpg, system)); u = r.get("usage") or {}
        return "".join(b.get("text", "") for b in r["output"]["message"]["content"]), int(u.get("inputTokens") or 0), int(u.get("outputTokens") or 0)
    def _one(self, item):
        i, jpg = item
        try:
            txt, a, b = self._call(jpg, None); res = {"text": txt, "in_tok": a, "out_tok": b}
            if self.fields_prompt:
                ftxt, a2, b2 = self._call(jpg, self.fields_prompt); j = parse_json_obj(ftxt)
                res["in_tok"] += a2; res["out_tok"] += b2
                if j is None: return i, {"error": "fields_unparsed"}
                res["fields"] = j
            res["usd"] = (res["in_tok"] * OPUS_PRICE[0] + res["out_tok"] * OPUS_PRICE[1]) / 1e6
            return i, res
        except Exception as e: return i, {"error": type(e).__name__}
    def read(self, items):
        with cf.ThreadPoolExecutor(self.workers) as ex: return dict(ex.map(self._one, items))


def parse_json_obj(text):
    try:
        j = json.loads(text); return j if isinstance(j, dict) else None
    except (TypeError, ValueError): pass
    m = re.search(r"\{.*\}", text or "", re.S)
    try: j = json.loads(m.group(0)) if m else None
    except ValueError: return None
    return j if isinstance(j, dict) else None


def opus_ok(res):
    """Opus output is accepted only when it has non-empty text (and, when fields were requested, parsed fields)."""
    return bool(res) and not res.get("error") and bool((res.get("text") or "").strip()) and (res.get("fields") is None or isinstance(res.get("fields"), dict))


# ---- cascade
def trim_runaway(text, expected_chars=None):
    """a runaway page keeps only its loop-free head: repeated tails / lines removed and at most 3x the expected length (what the Modal runaway_guard does server side)"""
    lg = loopguard(); return lg.clean(text)[: int(3 * (expected_chars or lg.EXPECTED_CHARS))]


def to_row(pid, res, thr, form_code=None, hint=None):
    """one MedGemma result -> read row. read_backend is medgemma_r only when MedGemma's page stands (no unsure reason)."""
    text = (res.get("text") or "") if not res.get("error") else ""
    if text and res.get("runaway"): text = trim_runaway(text)
    ptype = page_type_of(form_code, text, hint); conf = res.get("conf") if not res.get("error") else None; why = unsure_reason(res, conf, ptype, thr)
    row = {"id": pid, "page_type": ptype, "text": text, "fields": None, "medgemma_conf": None if conf is None else round(conf, 6), "medgemma_text": text, "runaway": res.get("runaway"), "finish": res.get("finish"),
           "read_backend": "medgemma_r" if why is None else "pending", "read_fallback_reason": why, "decided_by": "medgemma_r" if why is None else None, "opus_usd": 0.0, "out_tok": res.get("out_tok")}
    cut = thr.threshold(ptype)
    row["margin"] = round(conf / max(cut, 1e-9), 4) if (conf is not None and why in (None, "below_threshold")) else -1.0       # confidence relative to the type's own cut; -1 = no usable page (ranked first for Opus)
    return row


def read_cascade(pages, backend, thr, forms=None, hints=None, cache_path=None, log=print):
    """pages = {id: image path}. -> {id: row}. Successful MedGemma reads of an earlier run (cache_path) are reused; errors / timeouts are retried."""
    forms, hints = forms or {}, hints or {}; rows, cache = {}, {}
    if cache_path and os.path.isfile(cache_path):
        for l in open(cache_path):
            try: r = json.loads(l)
            except ValueError: continue
            if r.get("id") in pages and r.get("res") and not r["res"].get("error") and r.get("backend_key") == getattr(backend, "key", None): cache[r["id"]] = r["res"]
    items, results = [], dict(cache)
    for i in sorted(pages):
        if i in cache: continue
        try: items.append((i, page_jpeg(pages[i])))
        except Exception: results[i] = {"error": "ImageError"}
    if items: results.update(backend.read(items))
    if cache_path:
        os.makedirs(os.path.dirname(os.path.abspath(cache_path)), exist_ok=True)
        with open(cache_path, "a") as f:
            for i, res in results.items():
                if i not in cache and not res.get("error"): f.write(json.dumps({"id": i, "backend_key": getattr(backend, "key", None), "res": res}, ensure_ascii=False) + "\n")
    for i in sorted(pages): rows[i] = to_row(i, results.get(i) or {"error": "missing_result"}, thr, forms.get(i), hints.get(i))
    for r in rows.values(): r["threshold_digest"] = thr.digest
    return rows


def apply_opus(rows, pages, opus, max_share=0.05, cache_path=None):
    """Opus reads the pages MedGemma is unsure of: lowest margin first (errors / empty / runaway first), at most floor(max_share * n) pages. Accepted Opus output (opus_ok) -> read_backend opus.
    Opus failed / invalid / past the cap -> MedGemma's own text kept as read_backend medgemma_r_lowconf (flag read_lowconf) when there is any, else the page stays pending (no text is invented).
    Answers of earlier runs are cached (successes only) so a rerun never pays twice."""
    cache = {}
    if cache_path and os.path.isfile(cache_path):
        for l in open(cache_path):
            try: r = json.loads(l)
            except ValueError: continue
            cache[r["id"]] = r["res"]
    cand = sorted((i for i, r in rows.items() if r["read_backend"] == "pending"), key=lambda i: (rows[i]["margin"], rows[i]["medgemma_conf"] or 0.0, i))
    room = int(max_share * len(rows) + 1e-9); sel = cand[:room]; over = set(cand[room:]); todo = []
    for i in sel:
        if i not in cache:
            try: todo.append((i, page_jpeg(pages[i])))
            except Exception: cache[i] = {"error": "ImageError"}
    if todo:
        got = opus.read(todo); cache.update(got)
        if cache_path:
            with open(cache_path, "a") as f:
                for i, res in got.items():
                    if opus_ok(res): f.write(json.dumps({"id": i, "res": res}, ensure_ascii=False) + "\n")
    for i in cand:
        r = rows[i]; res = cache.get(i) if i in sel else None
        if opus_ok(res):
            r.update(text=res["text"], fields=res.get("fields"), read_backend="opus", decided_by="opus", opus_usd=round(res.get("usd") or 0.0, 6)); continue
        why = "opus_cap" if (i in over or res is None) else ("opus_error:" + str(res.get("error"))[:30] if res.get("error") else "opus_unsure")
        r["read_fallback_reason"] = f"{r['read_fallback_reason']}>{why}"
        if (r["medgemma_text"] or "").strip(): r.update(text=r["medgemma_text"], read_backend="medgemma_r_lowconf", decided_by="medgemma_r_lowconf", read_lowconf=True)
        else: r.update(text="", read_backend="pending", decided_by=None, read_lowconf=True)
    return rows


def summarize(rows, backend=None, thr=None, opus=None):
    n = len(rows); by = collections.Counter(r["read_backend"] for r in rows.values()); bt = collections.defaultdict(collections.Counter)
    for r in rows.values(): bt[r["page_type"]][r["read_backend"]] += 1
    why = collections.Counter((r["read_fallback_reason"] or "").split(">")[0].split(":")[0] for r in rows.values() if r["read_fallback_reason"])
    s = {"pages": n, "by_backend": dict(by), "by_page_type": {k: dict(v) for k, v in bt.items()}, "opus_pages": by.get("opus", 0), "opus_share": round(by.get("opus", 0) / n, 4) if n else None,
         "medgemma_share": round(by.get("medgemma_r", 0) / n, 4) if n else None, "lowconf_kept": by.get("medgemma_r_lowconf", 0), "pending": by.get("pending", 0),
         "unsure_share": round(sum(1 for r in rows.values() if r["read_fallback_reason"]) / n, 4) if n else None, "fallback_reasons": dict(why),
         "opus_usd": round(sum(r["opus_usd"] for r in rows.values()), 4), "threshold_digest": thr.digest if thr else None, "threshold_target": thr.target if thr else None}
    if backend is not None and hasattr(backend, "stats"): s["modal"] = {k: round(v, 2) if isinstance(v, float) else v for k, v in backend.stats.items()}
    return s
