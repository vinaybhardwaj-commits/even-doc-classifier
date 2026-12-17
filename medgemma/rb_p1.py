"""Reader B/C Phase 1 resolution tests (inference only, mrd-medgemma deployed reader).
  python medgemma/rb_p1.py render                 # hw holdout 300 re-rendered from mirror PDFs at long side 2400 -> ~/rcr/readerB/h1/img2400
  python medgemma/rb_p1.py hw <mode> [key]       # mode: hires | pan   (R11 adapter, TRANSCRIBE_PROMPT)   -> ~/rcr/readerB/h1/<mode>.jsonl
  python medgemma/rb_p1.py tab <mode> [key]      # mode: up24 | tile (r7, page_v1 prompt, OCR-200 tables) -> ~/rcr/readerB/tab/<mode>.jsonl
  python medgemma/rb_p1.py score
Gemma 4 has no Gemma-3 pan-and-scan: its processor keeps aspect and budgets max_soft_tokens=1120 per image (~2.6 MP). 'pan' = full page + 3 native-res overlapping strips as 4 images in one prompt (target stays the whole-page read)."""
import os, sys, io, json, time, subprocess, statistics as st
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image
R = os.path.expanduser("~/rcr/readerB"); H = f"{R}/h1"; T = f"{R}/tab"
for d in (H, T, f"{H}/img2400"): os.makedirs(d, exist_ok=True)
R11 = os.path.expanduser("~/rcr/r11")
def holdout300():
    import random
    rows = [json.loads(l) for l in open(f"{R11}/set/holdout.jsonl")]; random.Random(5).shuffle(rows); return rows[:300]
def jb(im, q=88):
    b = io.BytesIO(); im.save(b, "JPEG", quality=q); return b.getvalue()
def render():
    import fitz
    idx = json.load(open(os.path.expanduser("~/rcr/teach/obj_index.json"))); rows = holdout300(); byf = {}
    for r in rows: byf.setdefault(r["id"][:64], []).append(r["id"])
    for s, ids in byf.items():
        if all(os.path.exists(f"{H}/img2400/{i}.jpg") for i in ids): continue
        pdf = f"/tmp/bcw/{s}.pdf"
        subprocess.run(["/home/eta/google-cloud-sdk/bin/gcloud", "storage", "cp", "-q", f"gs://clinical-infra-mrd-drive-mirror/{idx[s]}", pdf], capture_output=True, check=True, env=dict(os.environ, CLOUDSDK_AUTH_ACCESS_TOKEN_FILE=os.path.expanduser("~/.gc_tok")))
        d = fitz.open(pdf)
        for i in ids:
            p = d[int(i.rsplit("_", 1)[1])]; w = max((x[2] for x in p.get_images()), default=0)
            z = min(4.0, max(1.0, (w / p.rect.width) if w else 150 / 72)); pm = p.get_pixmap(matrix=fitz.Matrix(z, z))
            im = Image.frombytes("RGB", (pm.width, pm.height), pm.samples); im.thumbnail((2400, 2400)); im.save(f"{H}/img2400/{i}.jpg", "JPEG", quality=90)
        os.remove(pdf)
def strips(im, n=3, ov=0.2):
    W, Hh = im.size; h = int(Hh / (n - (n - 1) * ov)); step = int(h * (1 - ov)); return [im.crop((0, min(k * step, Hh - h), W, min(k * step, Hh - h) + h)) for k in range(n)]
def drive(rd, items, name, outp, mt, logprobs=1):
    out, wall = [], 0.0
    for s in range(0, len(items), 16):
        r = rd.run_batch.remote(items[s:s + 16], max_tokens=mt, loop_guard=True, logprobs=logprobs); wall += r["wall_s"]
        out += [dict(id=x["id"], text=x["text"], finish=x["finish"], out_tok=x["out_tok"], in_tok=x["in_tok"], tok_lps=x.get("tok_lps")) for x in r["results"]]; print(name, len(out), "/", len(items), flush=True)
    with open(outp, "w") as f:
        for x in out: f.write(json.dumps(x, ensure_ascii=False) + "\n")
    open(f"{R}/runs.jsonl", "a").write(json.dumps(dict(name=name, n=len(items), gpu_s=wall, usd=wall / 3600 * 2.5, ts=time.time())) + "\n"); print("gpu_s", round(wall), "usd", round(wall / 3600 * 2.5, 2))
def hw(mode, key="ft/26b-r11"):
    import modal
    from classifier.ocr.engines import TRANSCRIBE_PROMPT
    rd = modal.Cls.from_name("mrd-medgemma", "ReaderA100")(key=key); items = []
    for r in holdout300():
        full = Image.open(f"{R11}/set/imgs/{r['image']}").convert("RGB"); hi = Image.open(f"{H}/img2400/{r['id']}.jpg").convert("RGB")
        if mode == "hires": jp = [jb(hi)]
        else: jp = [jb(full)] + [jb(s) for s in strips(hi)]
        user = "Process this page." if mode == "hires" else "Process this page. Image 1 is the whole page; images 2-4 are zoomed, overlapping horizontal strips of the same page (top, middle, bottom). Transcribe the whole page once."
        items.append(dict(id=r["id"], system=TRANSCRIBE_PROMPT, user=user, jpegs=jp))
    drive(rd, items, f"h1_{mode}", f"{H}/{mode}.jsonl", 3000)
def tab(mode, key="ft/26b-r7"):
    import modal, run_r5 as RR
    from classifier.ocr import common as oc
    from classifier.ocr.common import PAGES
    from r11_tile import bands, stitch
    os.environ["MG_R7"] = "1"; sys_p = RR.R5_SYSTEM + " Valid form_code values (use exactly one, or UNSURE): " + ",".join(json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema/page_v1.json")))["properties"]["form_code"]["enum"]) + "."
    ids = json.load(open(os.path.expanduser("~/rcr/ocr_bakeoff/sample.json")))["tables"]
    rd = modal.Cls.from_name("mrd-medgemma", "ReaderA100")(key=key); items = []; owner = {}
    for i in ids:
        im = Image.open(f"{PAGES}/{i}.png").convert("RGB")
        if mode == "up24": im = im.resize((int(im.width * 2400 / max(im.size)), int(im.height * 2400 / max(im.size))), Image.LANCZOS); parts = [im]
        else: up = im.resize((int(im.width * 1600 / im.width), int(im.height * 1600 / im.width)), Image.LANCZOS); parts = [up.crop((0, a, up.width, b)) for a, b in bands(up, 0.7, 0.25)]
        for k, p in enumerate(parts): items.append(dict(id=f"{i}#{k}", system=sys_p, user="Process this page.", jpegs=[jb(p)]))
    drive(rd, items, f"tab_{mode}", f"{T}/{mode}.raw.jsonl", 5000, logprobs=0)
    res = {json.loads(l)["id"]: json.loads(l) for l in open(f"{T}/{mode}.raw.jsonl")}
    from classifier.readextract.extract import parse_obj
    def tr(t):
        j = parse_obj(t); x = j.get("transcription") if isinstance(j, dict) else None
        return x if isinstance(x, str) else (RR.recover_transcription(t) or "")
    with open(f"{T}/{mode}.jsonl", "w") as f:
        for i in ids:
            ks = sorted((k for k in res if k.rsplit("#", 1)[0] == i), key=lambda k: int(k.rsplit("#", 1)[1]))
            f.write(json.dumps(dict(id=i, text=stitch([tr(res[k]["text"]) for k in ks]), n_parts=len(ks)), ensure_ascii=False) + "\n")
if __name__ == "__main__":
    a = sys.argv; {"render": lambda: render(), "hw": lambda: hw(*a[2:]), "tab": lambda: tab(*a[2:])}[a[1]]()
