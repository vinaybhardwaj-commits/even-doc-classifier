"""(a) Shadow-mode logging: run the classifier beside the production pipeline on every batch, log disagreements, never change a label and never train.
Hook (batch pipeline, after classify_page): shadow.shadow_batch(items, pipeline_results, reader, version, log) where items = [{id, jpeg}], pipeline_results = {id: classify_page() result}.
The log holds ids (sha_page), labels and model ids only: no page text, no patient identifiers. reader(items) -> list of reply texts (modal_reader below, or a stub in tests).
CLI replay of a finished batch: python -m cycle.shadow replay <pipeline.jsonl> <img_dir> <model_key> <version> <log.jsonl>"""
import json, os, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C
class ShadowLog:
    def __init__(self, path): self.path = path; self.lock = threading.Lock(); os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    def append(self, rec):
        with self.lock, open(self.path, "a") as f: f.write(json.dumps(rec, ensure_ascii=False) + "\n")
def shadow_batch(items, pipeline_results, reader, version, log, vocab=None, batch="", hospital=""):
    """-> list of records written. A failed/invalid model reply is logged as model_form_code=None (counted as a non-answer, never as a disagreement)."""
    vocab = vocab or C.codes(); texts = reader(items); out = []
    for it, t in zip(items, texts):
        p = pipeline_results.get(it["id"]) or {}; m = C.parse_cls(t, vocab)
        mf = m["form_code"] if m else None; pf = p.get("form_code")
        rec = dict(ts=int(time.time()), id=it["id"], batch=batch, hospital=hospital, version=version, pipeline_form_code=pf, decided_by=p.get("decided_by"), agreement=p.get("agreement"),
                   model_form_code=mf, model_blank=(m or {}).get("blank"), model_title=(m or {}).get("title_text"), answered=bool(m) and mf != "UNSURE",
                   disagree=bool(m) and mf not in (None, "UNSURE") and pf is not None and mf != pf)
        log.append(rec); out.append(rec)
    return out
def modal_reader(model_key, gpu="A100", vocab=None):
    """reader(items) -> texts via the deployed mrd-medgemma app (constrained form_code); items [{id, jpeg}]"""
    import modal
    vocab = vocab or C.codes(); sysm = C.cls_system(vocab); schema = C.cls_schema(vocab)
    rd = modal.Cls.from_name("mrd-medgemma", {"A100": "ReaderA100", "L40S": "ReaderL40S", "A10G": "ReaderA10G"}[gpu])(key=model_key)
    def read(items):
        r = rd.run_batch.remote([dict(id=i["id"], system=sysm, user="Process this page.", jpegs=[i["jpeg"]]) for i in items], max_tokens=300, loop_guard=False, guided_json=schema)
        return [x["text"] for x in r["results"]]
    return read
def replay(pipeline_jsonl, img_dir, model_key, version, log_path, chunk=32):
    pipe = {r["id"]: r for r in C.J(pipeline_jsonl)}; ids = [i for i in pipe if os.path.exists(f"{img_dir}/{i}.jpg")]; log = ShadowLog(log_path); rd = modal_reader(model_key); n = d = 0
    for s in range(0, len(ids), chunk):
        recs = shadow_batch([dict(id=i, jpeg=open(f"{img_dir}/{i}.jpg", "rb").read()) for i in ids[s:s + chunk]], pipe, rd, version, log); n += len(recs); d += sum(r["disagree"] for r in recs)
    print(f"shadow replay: {n} pages, {d} disagreements ({d / max(n, 1):.1%}) -> {log_path}")
if __name__ == "__main__":
    if sys.argv[1] == "replay": replay(*sys.argv[2:7])
