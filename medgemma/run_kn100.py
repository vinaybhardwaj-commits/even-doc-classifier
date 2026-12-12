"""Held-out real-Kannada eval (100 pages: 38 existing + 62 new Opus references; none in any training set).
python medgemma/run_kn100.py build            # render images + references under ~/rcr/kn100
python medgemma/run_kn100.py run <name> <model_key> <gpu>   # model_key e4b|26b|ft/<dir>; scores CER / Kannada CER / WER vs the Opus reference"""
import os, sys, json, glob, io, statistics
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
R = os.path.expanduser("~/rcr"); K = R + "/kn100"
def refs():
    H = json.load(open(R + "/medgemma/r4/holdout_kn.json")); want = set(H["have_ref"]); ref = {}
    for l in open(R + "/teach/out_kn62.jsonl"):
        r = json.loads(l); ref[r["page_id"]] = r["transcription"]
    for l in open(R + "/rx/rx.jsonl"):
        r = json.loads(l)
        if r.get("kind") == "read" and r["id"] in want: ref[r["id"]] = r["text"]
    for f in glob.glob(R + "/teach/out_*.jsonl"):
        for l in open(f):
            try: r = json.loads(l)
            except Exception: continue
            if r["page_id"] in want and r["page_id"] not in ref: ref[r["page_id"]] = r["transcription"]
    for f in [R + "/openvlm_train/train.jsonl", R + "/openvlm_train2/round2.jsonl"]:
        if os.path.exists(f):
            for l in open(f):
                r = json.loads(l)
                if r.get("task") == "read" and r["id"] in want and r["id"] not in ref and isinstance(r.get("target"), str): ref[r["id"]] = r["target"]
    return ref
def build():
    import fitz
    fitz.TOOLS.mupdf_display_errors(False); os.makedirs(K + "/pages", exist_ok=True); ref = refs(); ok = 0
    for i in ref:
        out = f"{K}/pages/{i}.png"; sha, pg = i.rsplit("_", 1)
        if not os.path.exists(out):
            p = f"{R}/objects/{sha}"; p = p if os.path.exists(p) else p + ".pdf"
            try:
                pm = fitz.open(p)[int(pg)].get_pixmap(dpi=120)
                if max(pm.width, pm.height) > 1600: k = 1600 / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width * k), int(pm.height * k), None)
                if pm.alpha or pm.n > 3: pm = fitz.Pixmap(fitz.csRGB, pm)
                pm.save(out)
            except Exception as e: print("miss", i[:14], repr(e)[:60]); continue
        ok += 1
    json.dump(ref, open(K + "/reference.json", "w"), ensure_ascii=False); print("refs", len(ref), "images ok", ok)
def run(name, key, gpu):
    import modal
    from PIL import Image
    from classifier.ocr.engines import TRANSCRIBE_PROMPT
    from classifier.ocr import metrics as m
    R5 = os.environ.get("R5") == "1"   # round-5 multi-task model: page_v1 system prompt, transcription read out of the JSON answer
    if R5:
        from run_r5 import R5_SYSTEM as TRANSCRIBE_PROMPT
        from classifier.readextract.extract import parse_obj
    ref = json.load(open(K + "/reference.json")); ids = [i for i in ref if os.path.exists(f"{K}/pages/{i}.png")]
    def jpg(i):
        im = Image.open(f"{K}/pages/{i}.png").convert("RGB"); b = io.BytesIO(); im.save(b, "JPEG", quality=85); return b.getvalue()
    rd = modal.Cls.from_name("mrd-medgemma", {"A100": "ReaderA100", "L40S": "ReaderL40S", "A10G": "ReaderA10G"}[gpu])(key=key); out = []
    for s in range(0, len(ids), 24):
        r = rd.run_batch.remote([dict(id=i, system=TRANSCRIBE_PROMPT, user="Process this page.", jpegs=[jpg(i)]) for i in ids[s:s + 24]], max_tokens=5000, loop_guard=True)
        out += r["results"]; print(len(out), "/", len(ids), flush=True)
    rows = []
    for r in out:
        if R5:
            j = parse_obj(r["text"]); r = dict(r, text=(j.get("transcription") if isinstance(j, dict) and isinstance(j.get("transcription"), str) else ""))
        t = ref[r["id"]]; rows.append(dict(id=r["id"], cer=m.cer(r["text"], t), kn_cer=m.kannada_cer(r["text"], t), wer=m.wer(r["text"], t), loop=bool(r.get("loop")), finish=r["finish"]))
        open(f"{K}/out_{name}.jsonl", "a").write(json.dumps(dict(id=r["id"], text=r["text"], finish=r["finish"]), ensure_ascii=False) + "\n")
    kc = [x["kn_cer"] for x in rows if x["kn_cer"] is not None]
    s = dict(name=name, n=len(rows), cer_mean=statistics.mean(x["cer"] for x in rows), cer_median=statistics.median(x["cer"] for x in rows), kn_cer_mean=statistics.mean(kc), kn_cer_median=statistics.median(kc),
             wer_mean=statistics.mean(x["wer"] for x in rows), cer_gt50=sum(x["cer"] > .5 for x in rows), loops=sum(x["loop"] for x in rows), at_cap=sum(x["finish"] == "length" for x in rows))
    json.dump(dict(summary=s, rows=rows), open(f"{K}/scores_{name}.json", "w"), ensure_ascii=False, indent=1); print(json.dumps(s))
if __name__ == "__main__":
    build() if sys.argv[1] == "build" else run(*sys.argv[2:5])
