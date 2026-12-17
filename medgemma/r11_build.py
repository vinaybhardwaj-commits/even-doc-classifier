"""R11 Step B dataset: handwritten pages, full-page READ rows (TRANSCRIBE_PROMPT -> Opus transcription), Opus reads only. Never Sonnet.
  python medgemma/r11_build.py <opus_reads.jsonl> [more.jsonl ...]   (streams: download PDF, render the wanted pages, delete the PDF; resumable)
Split: 10% of FILES -> hw-own-holdout (sha[:8] % 10 == 0). Holdout rows are never trained on.
Every row goes through cycle.exclusion (hard assert). Output (PHI, off-repo): ~/rcr/r11/set/{train.jsonl,holdout.jsonl,done.jsonl,imgs/}
Tiled bands are NOT trained in this round (alignment of the Opus text to bands needs line boxes we do not have); full page only."""
import os, sys, json, re, subprocess, hashlib, collections, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from concurrent.futures import ThreadPoolExecutor
import fitz
from PIL import Image
from cycle import exclusion as X
from classifier.ocr.engines import TRANSCRIBE_PROMPT
H = os.path.expanduser("~/rcr"); O = f"{H}/r11"; SET = f"{O}/set"; os.makedirs(f"{SET}/imgs", exist_ok=True); os.makedirs(f"{O}/tmp", exist_ok=True)
HW = {"HANDWRITTEN_NOTE_UNTITLED","PROGRESS_NOTE","OPERATIVE_NOTE_HANDWRITTEN","REGULAR_DRUG_PRESCRIPTIONS","ER_ASSESSMENT_AND_OBSERVATION","NURSES_PROGRESS_NOTES","CROSS_CONSULT_REPLY","OPD_RECORD","NARCOTIC_PRESCRIPTION"}
KN = re.compile("[ಀ-೿]")
def degenerate(t):
    L = [l.strip() for l in t.split("\n") if l.strip()]
    if len(L) > 12 and len(set(L)) < 0.5 * len(L): return True
    return len(re.findall(r"\[illegible\]", t)) > 0.25 * max(1, len(t.split()))
def sha(i): return i.rsplit("_", 1)[0]
def holdout_file(s, sample_files=()): return int(s[:8], 16) % 10 == 0   # Step A bake-off files are NOT held out (they were an inference-only comparison); R11 is scored on this 10% + OCR-200
def main(srcs):
    ex = X.load(); idx = json.load(open(f"{H}/teach/obj_index.json"))
    S = json.load(open(f"{O}/sample.json")); sample_files = {sha(r["id"]) for k in S for r in S[k]}
    rows = []
    for f in srcs:
        for l in open(f):
            r = json.loads(l)
            if r.get("engine") != "bedrock-opus" or r["form_code"] not in HW: continue    # Opus reads only
            t = r["transcription"].strip()
            if not (150 <= len(t) <= 6000) or degenerate(t) or sha(r["page_id"]) not in idx: continue
            rows.append(r)
    seen = set(); uniq = []
    for r in rows:
        if r["page_id"] not in seen: seen.add(r["page_id"]); uniq.append(r)
    byfile = collections.defaultdict(list)
    for r in uniq: byfile[sha(r["page_id"])].append(r)
    done = {json.loads(l)["file"] for l in open(f"{SET}/done.jsonl")} if os.path.exists(f"{SET}/done.jsonl") else set()
    todo = [s for s in byfile if s not in done]; lock = threading.Lock(); print("pages", len(uniq), "files", len(byfile), "todo files", len(todo), flush=True)
    def one(s):
        pdf = f"{O}/tmp/{s}.pdf"; out = []
        try:
            subprocess.run(["/home/eta/google-cloud-sdk/bin/gcloud", "storage", "cp", "-q", f"gs://clinical-infra-mrd-drive-mirror/{idx[s]}", pdf], capture_output=True, check=True, env=dict(os.environ, CLOUDSDK_AUTH_ACCESS_TOKEN_FILE=os.path.expanduser("~/.gc_tok")))
            d = fitz.open(pdf)
            for r in byfile[s]:
                pg = int(r["page_id"].rsplit("_", 1)[1]); p = d[pg]; w = max((i[2] for i in p.get_images()), default=0)
                z = min(3.0, max(1.0, (w / p.rect.width) if w else 150 / 72)); pm = p.get_pixmap(matrix=fitz.Matrix(z, z))
                im = Image.frombytes("RGB", (pm.width, pm.height), pm.samples); im.thumbnail((1600, 1600)); name = r["page_id"] + ".jpg"; im.save(f"{SET}/imgs/{name}", "JPEG", quality=88)
                out.append(dict(id=r["page_id"], task="read", image=name, system=TRANSCRIBE_PROMPT, user="Process this page.", target=r["transcription"].strip(), form=r["form_code"], file=s, src="opus",
                                holdout=holdout_file(s, sample_files), img_sha=hashlib.sha256(open(f"{SET}/imgs/{name}", "rb").read()).hexdigest()))
        except Exception as e: print("fail", s[:8], str(e)[:80], flush=True); return
        finally:
            if os.path.exists(pdf): os.remove(pdf)
        with lock:
            with open(f"{SET}/rows.jsonl", "a") as f:
                for o in out: f.write(json.dumps(o, ensure_ascii=False) + "\n")
            open(f"{SET}/done.jsonl", "a").write(json.dumps(dict(file=s, n=len(out))) + "\n")
    with ThreadPoolExecutor(16) as e: list(e.map(one, todo))
    finalize()
def finalize():
    ex = X.load(); R = [json.loads(l) for l in open(f"{SET}/rows.jsonl")]
    for r in R: r["holdout"] = holdout_file(r["file"])
    tr = [r for r in R if not r["holdout"] and not ex.hit(r["id"])]; ho = [r for r in R if r["holdout"]]
    assert not {r["file"] for r in tr} & {r["file"] for r in ho}
    n = X.write_jsonl(f"{SET}/train.jsonl", tr, ex, "R11 hw train");
    with open(f"{SET}/holdout.jsonl", "w") as f:
        for r in ho: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("train", n, "files", len({r["file"] for r in tr}), "holdout", len(ho), "files", len({r["file"] for r in ho}), "excluded-dropped", len(R) - len(tr) - len(ho))
if __name__ == "__main__":
    main(sys.argv[1:]) if sys.argv[1:] else finalize()
