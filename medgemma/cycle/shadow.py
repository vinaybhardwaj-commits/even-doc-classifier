"""(a) Shadow-mode logging: run the classifier beside the production pipeline on every batch, log disagreements, never change a label and never train.
Hook (batch pipeline, after classify_page): shadow.shadow_batch(items, pipeline_results, reader, version, log) where items = [{id, jpeg}], pipeline_results = {id: classify_page() result}.
The log holds ids (sha_page), labels and model ids only: no page text, no patient identifiers. reader(items) -> list of reply texts (modal_reader below, or a stub in tests).
OFF BY DEFAULT: enabled only when env MRD_SHADOW=1 (or enabled=True); only pages the pipeline did NOT decide by a title rule are shadowed (the classifier's job is the untitled pages); it never raises into the batch.
Per batch the log goes to gs://clinical-infra-mrd-drive-mirror/pipeline/shadow/<batch>.jsonl (maybe_shadow -> publish). routing_backend(reader) gives the same classifier as a `medgemma_c` backend for classifier/run/routing.py (shadow list of the classify stage).
CLI replay of a finished batch: python -m cycle.shadow replay <pipeline.jsonl> <img_dir> <model_key> <version> <log.jsonl>"""
import json, os, subprocess, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C
class ShadowLog:
    def __init__(self, path): self.path = path; self.lock = threading.Lock(); os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    def append(self, rec):
        with self.lock, open(self.path, "a") as f: f.write(json.dumps(rec, ensure_ascii=False) + "\n")
def shadow_batch(items, pipeline_results, reader, version, log, vocab=None, batch="", hospital="", only_untitled=True):
    """-> list of records written. A failed/invalid model reply is logged as model_form_code=None (counted as a non-answer, never as a disagreement)."""
    vocab = vocab or C.codes()
    if only_untitled: items = [it for it in items if is_untitled(pipeline_results.get(it["id"]))]
    texts = reader(items) if items else []; out = []
    for it, t in zip(items, texts):
        conf = t.get("conf") if isinstance(t, dict) else None; t = t.get("text") if isinstance(t, dict) else t        # reader may return {text, conf} (calibrated confidence)
        p = pipeline_results.get(it["id"]) or {}; m = C.parse_cls(t, vocab)
        mf = m["form_code"] if m else None; pf = p.get("form_code")
        rec = dict(ts=int(time.time()), id=it["id"], batch=batch, hospital=hospital, version=version, pipeline_form_code=pf, decided_by=p.get("decided_by"), agreement=p.get("agreement"),
                   model_form_code=mf, model_blank=(m or {}).get("blank"), model_title=(m or {}).get("title_text"), model_conf=conf, answered=bool(m) and mf != "UNSURE",
                   disagree=bool(m) and mf not in (None, "UNSURE") and pf is not None and mf != pf)
        log.append(rec); out.append(rec)
    return out
BUCKET = "clinical-infra-mrd-drive-mirror"; PREFIX = "pipeline/shadow"
def enabled(env=os.environ): return str(env.get("MRD_SHADOW", "")).strip().lower() in ("1", "true", "yes", "on")
def is_untitled(p): return not str((p or {}).get("decided_by") or "").startswith("title_rule")
def gsutil_cp(local, uri): subprocess.run(["gsutil", "-q", "cp", local, uri], check=True, timeout=300)
def publish(local, batch, uploader=gsutil_cp, bucket=BUCKET):
    """-> gs:// uri written (raises on upload failure; maybe_shadow catches it)"""
    uri = f"gs://{bucket}/{PREFIX}/{batch}.jsonl"; uploader(local, uri); return uri
def maybe_shadow(batch, items, pipeline_results, reader, version, out_dir, hospital="", uploader=gsutil_cp, env=os.environ, enable=None, log=print):
    """the one call the batch pipeline makes (after classify, before the stage output is final). -> summary dict, or None when shadow is off. Never raises: a shadow failure is logged and the batch goes on."""
    if not (enabled(env) if enable is None else enable): return None
    try:
        path = os.path.join(out_dir, f"{batch}.jsonl"); recs = shadow_batch(items, pipeline_results, reader, version, ShadowLog(path), batch=batch, hospital=hospital)
        uri = None
        try: uri = publish(path, batch, uploader)
        except Exception as e: log(f"shadow: upload failed ({type(e).__name__}); log kept at {path}")
        ans = [r for r in recs if r["answered"]]
        return dict(batch=batch, pages=len(recs), answered=len(ans), disagreements=sum(r["disagree"] for r in recs), uri=uri, path=path)
    except Exception as e:
        log(f"shadow: skipped ({type(e).__name__}: {str(e)[:80]})"); return dict(batch=batch, error=type(e).__name__)
def routing_backend(reader, vocab=None):
    """backend for classifier/run/routing.py: page {id, image bytes} -> {answer, confidence}. The reader returns the reply text (confidence: use a reader that returns tok_lps and cycle.calibrate.label_conf)."""
    vocab = vocab or C.codes()
    def call(page):
        t = reader([dict(id=page["id"], jpeg=page["image"])])[0]; m = C.parse_cls(t, vocab)
        return {"answer": m["form_code"] if m else None, "confidence": None}
    return call
def modal_reader(model_key, gpu="A100", vocab=None, with_conf=True):
    """reader(items) -> texts via the deployed mrd-medgemma app (constrained form_code); items [{id, jpeg}]"""
    import modal
    vocab = vocab or C.codes(); sysm = C.cls_system(vocab); schema = C.cls_schema(vocab)
    rd = modal.Cls.from_name("mrd-medgemma", {"A100": "ReaderA100", "L40S": "ReaderL40S", "A10G": "ReaderA10G"}[gpu])(key=model_key)
    def read(items):
        r = rd.run_batch.remote([dict(id=i["id"], system=sysm, user="Process this page.", jpegs=[i["jpeg"]]) for i in items], max_tokens=300, loop_guard=False, guided_json=schema, logprobs=(5 if with_conf else 0))
        if not with_conf: return [x["text"] for x in r["results"]]
        from cycle import calibrate as CAL
        return [{"text": x["text"], "conf": (CAL.label_conf(x["text"], x.get("tok_lps")) or {}).get("conf_seq")} for x in r["results"]]
    return read
def replay(pipeline_jsonl, img_dir, model_key, version, log_path, chunk=32):
    pipe = {r["id"]: r for r in C.J(pipeline_jsonl)}; ids = [i for i in pipe if os.path.exists(f"{img_dir}/{i}.jpg")]; log = ShadowLog(log_path); rd = modal_reader(model_key); n = d = 0
    for s in range(0, len(ids), chunk):
        recs = shadow_batch([dict(id=i, jpeg=open(f"{img_dir}/{i}.jpg", "rb").read()) for i in ids[s:s + chunk]], pipe, rd, version, log); n += len(recs); d += sum(r["disagree"] for r in recs)
    print(f"shadow replay: {n} pages, {d} disagreements ({d / max(n, 1):.1%}) -> {log_path}")
if __name__ == "__main__":
    if sys.argv[1] == "replay": replay(*sys.argv[2:7])
