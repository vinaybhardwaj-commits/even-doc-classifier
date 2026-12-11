"""Resumable per-document pipeline: flags -> READ each page -> EXTRACT the document. Output is append-only JSONL:
  kind=read    one per page   (label, cls, engine, text, confidence, cost)
  kind=extract one per document (page_ids, engine, per-field engine/confidence, cost, escalation)
  kind=error   one per failed stage (ignored on resume, so it is retried; its cost still counts)"""
import json, os, threading
from concurrent.futures import ThreadPoolExecutor
from classifier.segment import segment
from . import router, schemas, read as rd, extract as ex
from .cost import BudgetExceeded, CostMeter, Limiter
from .engines import CallFailed


def read_jsonl(p):
    if not os.path.exists(p):
        return []
    out = []
    for line in open(p, encoding="utf-8"):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass  # torn last line after a crash: skipped, redone
    return out


def load_image(path, maxside=1600, quality=85):
    import io
    from PIL import Image
    im = Image.open(path).convert("RGB")
    s = maxside / max(im.size)
    if s < 1:
        im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=quality)
    return b.getvalue()


def build_documents(pages, cls_of):
    """pages: list of page dicts. Uses `doc_id` if given; else the SEGMENT-V0 segmenter per `file` (needs `page` ints); else one doc per page."""
    docs, by_file = {}, {}
    for p in pages:
        if p.get("doc_id"):
            docs.setdefault(p["doc_id"], []).append(p)
        elif p.get("file") is not None and isinstance(p.get("page"), int):
            by_file.setdefault(p["file"], []).append(p)
        else:
            docs[p["id"]] = [p]
    for f, ps in by_file.items():
        segs = segment([{"page": p["page"], "cls": cls_of[p["id"]], "printed_title": p.get("printed_title"), "blank": p.get("blank")} for p in ps],
                       title_split=any(p.get("printed_title") for p in ps))
        for s in segs:
            docs[f"{f}#{s['start_page']}-{s['end_page']}"] = [p for p in sorted(ps, key=lambda p: p["page"]) if s["start_page"] <= p["page"] <= s["end_page"]]
    return docs


def doc_class(ps, cls_of):
    cs = [cls_of[p["id"]] for p in ps if cls_of[p["id"]] != "BLANK"]
    return max(set(cs), key=cs.count) if cs else "BLANK"


class Runner:
    def __init__(self, out, engines, meter, limiter, loader=load_image, flags="auto", docai=None, workers=None):
        self.out, self.engines, self.meter, self.limiter, self.loader = out, engines, meter, limiter, loader
        self.flags_mode, self.docai, self.workers = flags, docai, workers or limiter.cap
        self.lock, self.stop = threading.Lock(), threading.Event()
        self.f = None
        self.stats = {"reads": 0, "extracts": 0, "errors": 0, "skipped_done": 0}
        self.written_usd = 0.0

    def bump(self, k):
        with self.lock:
            self.stats[k] += 1

    def write(self, rec):
        with self.lock:
            self.written_usd += rec.get("cost_usd", 0) or 0
            self.f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.f.flush()

    def flags_for(self, page, label):
        """-> (handwritten, kannada, source, cost). Page fields beat label hints beat the Gemini detector; unknown stays None."""
        hw, kn = page.get("handwritten"), page.get("kannada")
        if hw is not None and kn is not None:
            return hw, kn, "page", 0.0
        h = router.label_hints(label)
        hw = hw if hw is not None else h.get("handwritten")
        if hw is not None and kn is None and hw:   # handwritten already routes to Opus; Kannada cannot change the engine
            return hw, kn, "label", 0.0
        if self.flags_mode == "none" or "gflash" not in self.engines:
            return hw, kn, "none", 0.0
        flags, c = rd.detect_flags(self.engines["gflash"], self.loader(page["path"]))
        if flags is None:
            return hw, kn, "detector_failed", c
        return (hw if hw is not None else flags["handwritten"]), (kn if kn is not None else flags["kannada"]), "gemini_flash", c

    def do_read(self, page, label, cls, doc_id):
        hw, kn, src, fcost = self.flags_for(page, label)
        name, why = router.read_engine(hw, kn)
        jpeg = self.loader(page["path"])
        cost, rec = fcost, None
        try:
            r, conf = rd.read_page(self.engines[name], jpeg)
            cost += r.cost_usd
            rec = {"kind": "read", "id": page["id"], "doc_id": doc_id, "label": label, "cls": cls, "engine": name, "route_reason": why,
                   "flags": {"handwritten": hw, "kannada": kn, "source": src}, "text": r.text, "confidence": conf, "cost_usd": round(cost, 6),
                   "in_tok": r.in_tok, "out_tok": r.out_tok, "latency_s": r.latency_s}
        except CallFailed as e:
            cost += e.cost_usd
            if self.docai is not None:
                try:
                    raw = open(page["path"], "rb").read()
                    r = self.docai.invoke("", [raw])
                    cost += r.cost_usd
                    rec = {"kind": "read", "id": page["id"], "doc_id": doc_id, "label": label, "cls": cls, "engine": "docai", "route_reason": f"fallback:{name}_failed",
                           "flags": {"handwritten": hw, "kannada": kn, "source": src}, "text": r.text, "confidence": min(0.5, rd.read_confidence(r.text)),
                           "cost_usd": round(cost, 6), "in_tok": 0, "out_tok": 0, "latency_s": r.latency_s}
                except CallFailed as e2:
                    cost += e2.cost_usd
            if rec is None:
                self.bump("errors")
                self.write({"kind": "error", "stage": "read", "id": page["id"], "error": str(e)[:200], "cost_usd": round(cost, 6)})
                return None
        self.write(rec)
        self.bump("reads")
        return rec

    def do_doc(self, doc_id, ps, cls_of, label_of, done_reads, done_docs):
        cls = doc_class(ps, cls_of)
        texts = {}
        if router.reads(cls):
            for p in ps:
                if self.stop.is_set():
                    return
                if p["id"] in done_reads:
                    texts[p["id"]] = done_reads[p["id"]]["text"]
                    self.bump("skipped_done")
                elif router.reads(cls_of[p["id"]]):
                    r = self.do_read(p, label_of[p["id"]], cls_of[p["id"]], doc_id)
                    if r:
                        texts[p["id"]] = r["text"]
        if doc_id in done_docs or router.extract_plan(cls) is None or self.stop.is_set():
            return
        try:
            imgs = [self.loader(p["path"]) for p in ps if cls_of[p["id"]] != "BLANK"]
            body = ex.extract_document(self.engines, cls, imgs, "\n".join(texts.values()))
            self.write({"kind": "extract", "doc_id": doc_id, "cls": cls, "page_ids": [p["id"] for p in ps], **body})
            self.bump("extracts")
        except CallFailed as e:
            self.bump("errors")
            self.write({"kind": "error", "stage": "extract", "id": doc_id, "error": str(e)[:200], "cost_usd": round(e.cost_usd, 6)})

    def _guard(self, fn, *a):
        try:
            fn(*a)
        except BudgetExceeded:
            self.stop.set()
        except Exception as e:  # one bad document must not kill the run; it is logged and retried on resume
            self.bump("errors")
            self.write({"kind": "error", "stage": "crash", "id": a[0], "error": f"{type(e).__name__}: {str(e)[:160]}", "cost_usd": 0})

    def run(self, pages, labels, l1s=None):
        l1s = l1s or {}
        label_of = {p["id"]: labels.get(p["id"]) for p in pages}
        cls_of = {i: router.resolve_class(l, l1s.get(i)) if l else "OTHER" for i, l in label_of.items()}
        for p in pages:
            if p.get("blank"):
                cls_of[p["id"]] = "BLANK"     # a page the blank detector already flagged is never read or extracted
        docs = build_documents(pages, cls_of)
        prior = read_jsonl(self.out)
        done_docs = {r["doc_id"] for r in prior if r.get("kind") == "extract"}
        # keep a transcript in memory only while its document still needs extraction (63k pages of text would not fit comfortably)
        done_reads = {r["id"]: ({"text": r["text"]} if r.get("doc_id") not in done_docs else {"text": ""}) for r in prior if r.get("kind") == "read"}
        del prior
        start_spent = self.meter.spent
        todo = [(d, ps) for d, ps in docs.items()
                if any(p["id"] not in done_reads and router.reads(cls_of[p["id"]]) for p in ps) or (d not in done_docs and router.extract_plan(doc_class(ps, cls_of)))]
        os.makedirs(os.path.dirname(os.path.abspath(self.out)), exist_ok=True)
        if os.path.exists(self.out) and os.path.getsize(self.out):
            with open(self.out, "rb") as g:
                g.seek(-1, 2)
                torn = g.read(1) != b"\n"
        else:
            torn = False
        self.f = open(self.out, "a", encoding="utf-8")
        if torn:  # crash mid-write left a partial line: terminate it so the next record is not glued onto it
            self.f.write("\n")
        try:
            with ThreadPoolExecutor(self.workers) as pool:
                for d, ps in todo:
                    pool.submit(self._guard, self.do_doc, d, ps, cls_of, label_of, done_reads, done_docs)
        finally:
            # any spend that never reached a record (budget stop mid-retry, crash, billed-then-failed call) goes in the file so a resume sees it
            gap = self.meter.spent - start_spent - self.written_usd
            if gap > 1e-9:
                self.write({"kind": "spend_adjust", "cost_usd": round(gap, 6)})
            self.f.close()
        return {"docs_total": len(docs), "docs_todo": len(todo), **self.stats, "stopped_on_budget": self.stop.is_set(),
                "spent_usd": round(self.meter.spent, 4), "by_engine": self.meter.by_engine, "peak_concurrency": self.limiter.peak}


def prior_spend(out):
    return sum(r.get("cost_usd", 0) or 0 for r in read_jsonl(out))
