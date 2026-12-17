"""v2.1 runner: one combined call per page (transcription + fields + identity), optional cheap first reader (Gemini Flash + QC gate).
Writes the same append-only JSONL as v2 (kind=read per page, kind=extract per document, kind=error, spend_adjust) so downstream code and resume are unchanged.
Cost attribution: a page's whole cost (flag detector, cheap attempt, fallback call) is on its read record; the extract record carries 0 for calls shared with the
read, and the real cost only when it had to re-run a page whose read was already on file."""
from dataclasses import dataclass, field
from . import router, schemas, read as rd, extract as ex, combined, qc
from .cost import BudgetExceeded
from .engines import CallFailed
from .pipeline import Runner, doc_class

CHEAP_EXCLUDED = {"PRESCRIPTION", "CLINICAL_NOTES"}      # handwriting-prone classes never go to the cheap reader
CHEAP_ENGINE = "gflash"
# Which page types use the ONE combined call (True) vs the v2 two calls (False). Default per orchestrator decision after the 46-page pilot:
# only printed pages (printed, outside reports, poor scans) are no worse than v2; handwritten, Kannada and ruled-table pages keep v2.
COMBINE = {"printed": True, "handwritten": False, "kannada": False, "table": False, "unknown": False}


def page_type(hw, kn, tabular):
    """Unknown flags (detector failed / not run) keep the v2 two calls: the combined call is only for pages known to be printed."""
    return "kannada" if kn else "handwritten" if hw else "unknown" if (hw is None or kn is None) else "table" if tabular else "printed"


class Deferred(Exception):
    """Batch prepare: the cheap reader did not accept this page, so the whole document goes to the batch."""
    def __init__(self, cost, calls, reasons):
        super().__init__("deferred")
        self.cost, self.calls, self.reasons = cost, calls, reasons


@dataclass
class PageResult:
    id: str
    doc_id: str
    label: str
    page_cls: str
    engine: str
    route_reason: str
    flags: dict
    text: str
    norm: dict          # normalised {"identity","fields"} or None (page had no extraction)
    cost: float = 0.0
    in_tok: int = 0
    out_tok: int = 0
    latency_s: float = 0.0
    calls: list = field(default_factory=list)
    qc_reasons: list = field(default_factory=list)
    cheap: bool = False
    legacy: bool = False
    norm_engine: str = None     # engine that produced the fields when it differs from the read engine (split pages: sonnet)


def cheap_eligible(cls, hw, kn):
    """Typed/printed only: both flags explicitly False (unknown -> Sonnet), and not a handwriting-prone class."""
    return hw is False and kn is False and cls not in CHEAP_EXCLUDED


def read_record(pr, had_read_cost=True):
    return {"kind": "read", "id": pr.id, "doc_id": pr.doc_id, "label": pr.label, "cls": pr.page_cls, "engine": pr.engine, "route_reason": pr.route_reason,
            "flags": pr.flags, "text": pr.text, "confidence": rd.read_confidence(pr.text) if pr.engine != "docai" else min(0.5, rd.read_confidence(pr.text)),
            "cost_usd": round(pr.cost, 6), "in_tok": pr.in_tok, "out_tok": pr.out_tok, "latency_s": pr.latency_s,
            **{k: pr.flags[k] for k in ("read_backend", "medgemma_conf", "read_fallback_reason", "decided_by", "page_type", "read_lowconf") if k in (pr.flags or {})}}


def extract_record(doc_id, cls, page_ids, results, reread_ids=()):
    """Merge per-page normalised fields into the v2 extract body. results: PageResults that carry a norm."""
    withn = [r for r in results if r.norm is not None]
    norms = [{s: dict(r.norm[s]) for s in ("identity", "fields")} for r in withn]
    for n in norms:   # _merge mutates lists in place: copy them
        for s in n:
            n[s] = {k: (list(v) if isinstance(v, list) else v) for k, v in n[s].items()}
    final = ex._merge(norms)
    engine = withn[0].norm_engine or withn[0].engine
    other = None
    reasons = sorted({f"cheap:{x}" for r in results for x in r.qc_reasons})
    rec = ex._field_records(cls, final, engine, other, engine)
    calls, cost = [], 0.0
    for r in withn:
        for c in r.calls:
            calls.append({**c, "page": r.id})
    for r in results:
        if r.id in reread_ids:
            cost += r.cost
    return {"kind": "extract", "doc_id": doc_id, "cls": cls, "page_ids": page_ids, "engine": engine, "escalated": bool(reasons),
            "escalation_reasons": reasons, "calls": calls, "cost_usd": round(cost, 6), "confidence": ex.doc_confidence(cls, rec),
            "identity": rec["identity"], "fields": rec["fields"]}


class Runner21(Runner):
    def __init__(self, *a, cheap=False, defer=None, **kw):
        """defer: a list. When given (batch prepare), a document that is not fully accepted by the cheap reader is not sent to the main reader here;
        its per-page routing is appended to `defer` for the batch builder instead."""
        super().__init__(*a, **kw)
        self.defer = defer
        self._pre = {}
        self.cheap = cheap and CHEAP_ENGINE in self.engines
        self.stats.update({"cheap_tried": 0, "cheap_accepted": 0, "cheap_fallback": 0, "legacy_pages": 0, "cheap_doc_reverted": 0, "split_table": 0, "split_handwritten": 0, "split_kannada": 0, "split_unknown": 0})

    # ---- one page ----------------------------------------------------------------------------------------------
    def process_page(self, page, label, page_cls, doc_cls, doc_id, extracting, jpeg=None, force_main=False, pre=None, defer_main=False):
        hw, kn, src, cost = pre or self.flags_for(page, label)
        name, why = router.read_engine(hw, kn)
        flags = {"handwritten": hw, "kannada": kn, "source": src}
        jpeg = jpeg or self.loader(page["path"])
        calls, qreasons = [], []
        base = dict(id=page["id"], doc_id=doc_id, label=label, page_cls=page_cls, flags=flags)
        if not extracting:   # class with no extraction (e.g. bank document): transcription only, as in v2
            r, _ = rd.read_page(self.engines[name], jpeg)
            return PageResult(**base, engine=name, route_reason=why, text=r.text, norm=None, cost=cost + r.cost_usd, in_tok=r.in_tok, out_tok=r.out_tok,
                              latency_s=r.latency_s, calls=[{"engine": name, "cost_usd": round(r.cost_usd, 6), "role": "read_only"}])
        ptype = page_type(hw, kn, name == "sonnet" and not force_main and qc.is_tabular(jpeg))
        if not COMBINE[ptype] and not force_main:   # v2 two calls (read + extract) for this page type
            self.bump("split_" + ptype)
            return self._legacy(base, page, name, f"split_{ptype}", doc_cls, jpeg, cost, calls, qreasons, reason=f"split_{ptype}")
        if self.cheap and not force_main and cheap_eligible(doc_cls, hw, kn):
            self.bump("cheap_tried")
            try:
                r, text, norm = combined.run_page(self.engines[CHEAP_ENGINE], doc_cls, jpeg)
                cost += r.cost_usd
                qreasons = qc.page_reasons(doc_cls, jpeg, text, norm)
                if not qreasons:
                    self.bump("cheap_accepted")
                    calls.append({"engine": CHEAP_ENGINE, "cost_usd": round(r.cost_usd, 6), "in_tok": r.in_tok, "out_tok": r.out_tok, "role": "cheap_accepted"})
                    return PageResult(**base, engine=CHEAP_ENGINE, route_reason="cheap_first", text=text, norm=norm, cost=cost, in_tok=r.in_tok,
                                      out_tok=r.out_tok, latency_s=r.latency_s, calls=calls, cheap=True)
                calls.append({"engine": CHEAP_ENGINE, "cost_usd": round(r.cost_usd, 6), "role": "cheap_failed_qc"})
            except CallFailed as e:
                cost += e.cost_usd
                qreasons = ["cheap_call_failed"]
                calls.append({"engine": CHEAP_ENGINE, "cost_usd": round(e.cost_usd, 6), "role": "cheap_failed_call"})
            self.bump("cheap_fallback")
            if defer_main:
                raise Deferred(cost, calls, qreasons)
        eng = self.engines[name]
        try:
            r, text, norm = combined.run_page(eng, doc_cls, jpeg)
            cost += r.cost_usd
            calls.append({"engine": name, "cost_usd": round(r.cost_usd, 6), "in_tok": r.in_tok, "out_tok": r.out_tok, "role": "combined"})
            return PageResult(**base, engine=name, route_reason=why, text=text, norm=norm, cost=cost, in_tok=r.in_tok, out_tok=r.out_tok,
                              latency_s=r.latency_s, calls=calls, qc_reasons=qreasons)
        except CallFailed as e:      # truncated or never valid: the v2 two-call path for this page, so nothing is dropped
            cost += e.cost_usd
            calls.append({"engine": name, "cost_usd": round(e.cost_usd, 6), "role": "combined_failed"})
        self.bump("legacy_pages")
        return self._legacy(base, page, name, why, doc_cls, jpeg, cost, calls, qreasons)

    def _legacy(self, base, page, name, why, doc_cls, jpeg, cost, calls, qreasons, reason=None):
        try:
            r, _ = rd.read_page(self.engines[name], jpeg)
            text, eng, i, o, lat = r.text, name, r.in_tok, r.out_tok, r.latency_s
            cost += r.cost_usd
            calls.append({"engine": name, "cost_usd": round(r.cost_usd, 6), "role": "legacy_read"})
        except CallFailed as e:
            cost += e.cost_usd
            if self.docai is None:
                e.cost_usd = cost
                raise
            raw = open(page["path"], "rb").read()
            r = self.docai.invoke("", [raw])
            text, eng, i, o, lat = r.text, "docai", 0, 0, r.latency_s
            cost += r.cost_usd
            calls.append({"engine": "docai", "cost_usd": round(r.cost_usd, 6), "role": "legacy_read_docai"})
        norm = None
        try:
            n, c, ti, to = ex.run_engine(self.engines["sonnet"], doc_cls, [jpeg])
            norm, cost = n, cost + c
            calls.append({"engine": "sonnet", "cost_usd": round(c, 6), "in_tok": ti, "out_tok": to, "role": "legacy_extract"})
        except CallFailed as e:
            cost += e.cost_usd
            calls.append({"engine": "sonnet", "cost_usd": round(e.cost_usd, 6), "role": "legacy_extract_failed"})
        return PageResult(**base, engine=eng, norm_engine="sonnet" if norm is not None else None, route_reason=reason or f"legacy:{why}", text=text, norm=norm, cost=cost, in_tok=i, out_tok=o, latency_s=lat,
                          calls=calls, qc_reasons=qreasons, legacy=True)

    def _defer_doc(self, doc_id, ps, cls_of, label_of, cls, with_fields, extracting, done_reads):
        """Batch prepare. True when the document was handed to `defer` (it must go through the batch), False when the cheap reader will handle it all."""
        todo = self._todo(ps, cls_of, extracting, done_reads)
        for p in todo:
            self._pre[p["id"]] = self.flags_for(p, label_of[p["id"]])
        if self.cheap and with_fields and todo and all(cheap_eligible(cls, self._pre[p["id"]][0], self._pre[p["id"]][1]) and not qc.is_tabular(self.loader(p["path"])) for p in todo):
            return False
        self._emit(doc_id, ps, cls_of, label_of, cls, with_fields, extracting, done_reads)
        return True

    @staticmethod
    def _todo(ps, cls_of, extracting, done_reads):
        return [p for p in ps if router.reads(cls_of[p["id"]]) and cls_of[p["id"]] != "BLANK" and (extracting or p["id"] not in done_reads)]

    def _emit(self, doc_id, ps, cls_of, label_of, cls, with_fields, extracting, done_reads):
        ents = []
        for p in self._todo(ps, cls_of, extracting, done_reads):
            hw, kn, src, c = self._pre[p["id"]]
            name, why = router.read_engine(hw, kn)
            ents.append({"id": p["id"], "path": p["path"], "doc_id": doc_id, "label": label_of[p["id"]], "page_cls": cls_of[p["id"]], "doc_cls": cls,
                         "engine": name, "route_reason": why, "flags": {"handwritten": hw, "kannada": kn, "source": src}, "with_fields": with_fields,
                         "had_read": p["id"] in done_reads, "split": with_fields and not COMBINE[page_type(hw, kn, name == "sonnet" and qc.is_tabular(self.loader(p["path"])))]})
        self.defer.append({"doc_id": doc_id, "doc_cls": cls, "page_ids": [p["id"] for p in ps], "extracting": extracting, "pages": ents})

    # ---- one document --------------------------------------------------------------------------------------------
    def do_doc(self, doc_id, ps, cls_of, label_of, done_reads, done_docs):
        cls = doc_class(ps, cls_of)
        extracting = router.extract_plan(cls) is not None and doc_id not in done_docs
        if not extracting and all(p["id"] in done_reads or not router.reads(cls_of[p["id"]]) for p in ps):
            return
        plan_has_fields = router.extract_plan(cls) is not None
        if self.defer is not None and self._defer_doc(doc_id, ps, cls_of, label_of, cls, plan_has_fields, extracting, done_reads):
            return
        results, jpegs = [], {}
        for p in ps:
            if self.stop.is_set():
                return
            pc = cls_of[p["id"]]
            if not router.reads(pc) or pc == "BLANK":
                continue
            if p["id"] in done_reads and not extracting:
                self.bump("skipped_done")
                continue
            try:
                jpegs[p["id"]] = self.loader(p["path"])
                results.append(self.process_page(p, label_of[p["id"]], pc, cls, doc_id, plan_has_fields, jpegs[p["id"]],
                                                 pre=self._pre.get(p["id"]) if self.defer is not None else None, defer_main=self.defer is not None))
            except BudgetExceeded:
                for r in results:      # keep the pages already paid for; the run stops
                    if r.id not in done_reads:
                        self.write(read_record(r))
                        self.bump("reads")
                raise
            except Deferred:
                self._emit(doc_id, ps, cls_of, label_of, cls, plan_has_fields, extracting, done_reads)
                return
            except CallFailed as e:
                self.bump("errors")
                self.write({"kind": "error", "stage": "page", "id": p["id"], "error": str(e)[:200], "cost_usd": round(e.cost_usd, 6)})
                for r in results:      # pages already finished (and paid for) are kept, as in v2; the document's extract is retried on resume
                    if r.id not in done_reads:
                        self.write(read_record(r))
                        self.bump("reads")
                return
        if extracting and any(r.cheap for r in results):
            dn = ex._merge([{s: {k: (list(v) if isinstance(v, list) else v) for k, v in r.norm[s].items()} for s in ("identity", "fields")} for r in results if r.norm])
            miss = qc.doc_reasons(cls, dn)
            if miss and self.defer is not None:      # batch prepare: the whole document goes to the batch instead
                self._emit(doc_id, ps, cls_of, label_of, cls, plan_has_fields, extracting, done_reads)
                return
            if miss:    # required fields missing after merging the cheap pages: every cheap page of this document is redone on the main reader
                for k, r in enumerate(results):
                    if r.cheap:
                        self.bump("cheap_doc_reverted")
                        p = next(x for x in ps if x["id"] == r.id)
                        n2 = self.process_page(p, label_of[r.id], r.page_cls, cls, doc_id, True, jpegs[r.id], force_main=True)
                        n2.cost += r.cost
                        n2.qc_reasons = list(miss)
                        n2.calls = r.calls + n2.calls
                        results[k] = n2
        for r in results:
            if r.id not in done_reads:
                self.write(read_record(r))
                self.bump("reads")
        if extracting and any(r.norm is not None for r in results):
            reread = {r.id for r in results if r.id in done_reads}
            self.write(extract_record(doc_id, cls, [p["id"] for p in ps], results, reread))
            self.bump("extracts")
        elif extracting:
            self.bump("errors")
            self.write({"kind": "error", "stage": "extract", "id": doc_id, "error": "no page produced fields", "cost_usd": 0})
