"""Reader C: Sonnet blind table labels on already-processed chart pages (Bedrock, USD cap 80).
  python medgemma/rb_tablelabel.py plan N     # choose N candidate pages (stratified by form code), sample-estimate cost on 15 pages, write ~/rcr/readerB/tbl/plan.json; refuses when estimate > cap
  python medgemma/rb_tablelabel.py run        # label every planned page (resumable) -> ~/rcr/readerB/tbl/sonnet.jsonl, images -> ~/rcr/readerB/imgs/<id>.jpg
Candidates: page type 'tables' by page-level form agreeing with the staging-manifest doc form, no usable read yet, exclusion guard + R11/R12 holdout files excluded. No patient data leaves Bedrock (same channel as all earlier reads)."""
import os, sys, json, io, re, time, random, subprocess, threading, collections
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rb_labels as L
from PIL import Image
O = L.O; D = f"{O}/tbl"; IM = f"{O}/imgs"; os.makedirs(D, exist_ok=True); os.makedirs(IM, exist_ok=True)
CAP = 80.0; PRICE = (3.0, 15.0)
PROMPT = ("You are a document OCR engine for scanned hospital records. This page is a chart or table (vitals, intake/output, drug chart, blood sugar, infusion, lab table or similar). "
 "Transcribe it as a table: one line per row, cells separated by ' | ', in row order, header row(s) first. Keep EVERY column, including empty cells (write nothing between the pipes), so every row of one table has the same number of cells; "
 "read each row left to right, never merge or skip columns, never reorder rows. Copy numbers, units, times and drug names exactly as written; use [illegible] for unreadable cells and [x] / [ ] for ticked / empty checkboxes. "
 "Text outside the table (title, patient banner, notes, signatures) goes on its own plain lines in reading order, above or below the table where it appears. Separate distinct tables with a blank line. Do not summarise, correct or comment. Output only the transcription.")
def candidates():
    import cycle.exclusion as XL
    X = XL.load(L.R); form = L.labels_forms(); docf, _ = L.manifest_forms(form); reads, _ = L.collect(form); have = {json.loads(l)["id"] for l in open(f"{O}/labels.jsonl")}
    c = collections.defaultdict(list)
    for i, code in form.items():
        if L.ptype(code) != "tables" or i in have or L.sha(i) in X.files or X.hit(i) or int(L.sha(i)[:8], 16) % 10 == 0: continue
        if i in docf and L.ptype(docf[i]) != "tables": continue
        c[code].append(i)
    return c
def pick(n, seed=3):
    c = candidates(); rnd = random.Random(seed)
    for v in c.values(): rnd.shuffle(v)
    out = []; k = 0
    while len(out) < n and any(c.values()):
        for code in sorted(c):
            if c[code] and len(out) < n: out.append(c[code].pop())
    return out, {k: len(v) for k, v in c.items()}
def render(ids):
    import fitz
    idx = json.load(open(os.path.expanduser("~/rcr/teach/obj_index.json"))); byf = collections.defaultdict(list)
    for i in ids: byf[L.sha(i)].append(i)
    ok = []
    for s, pg in byf.items():
        if all(os.path.exists(f"{IM}/{i}.jpg") for i in pg): ok += pg; continue
        pdf = f"/tmp/bcw/rt_{s[:12]}.pdf"
        try:
            subprocess.run(["/home/eta/google-cloud-sdk/bin/gcloud", "storage", "cp", "-q", f"gs://clinical-infra-mrd-drive-mirror/{idx[s]}", pdf], capture_output=True, check=True, env=dict(os.environ, CLOUDSDK_AUTH_ACCESS_TOKEN_FILE=os.path.expanduser("~/.gc_tok")))
            d = fitz.open(pdf)
            for i in pg:
                p = d[int(i.rsplit("_", 1)[1])]; w = max((x[2] for x in p.get_images()), default=0); z = min(3.0, max(1.0, (w / p.rect.width) if w else 150 / 72)); pm = p.get_pixmap(matrix=fitz.Matrix(z, z))
                im = Image.frombytes("RGB", (pm.width, pm.height), pm.samples); im.thumbnail((1600, 1600)); im.save(f"{IM}/{i}.jpg", "JPEG", quality=88); ok.append(i)
        except Exception as e: print("render fail", s[:8], str(e)[:80], flush=True)
        finally:
            if os.path.exists(pdf): os.remove(pdf)
    return ok
def client():
    from classifier.aws_federation import session
    return session(profile_name="bedrock").client("bedrock-runtime", region_name="ap-south-1")
def label(rt, i):
    jpeg = open(f"{IM}/{i}.jpg", "rb").read(); err = None
    for k in range(4):
        try:
            r = rt.converse(modelId="global.anthropic.claude-sonnet-5-5", system=[{"text": PROMPT}, {"cachePoint": {"type": "default"}}], inferenceConfig={"maxTokens": 8000},
                            messages=[{"role": "user", "content": [{"image": {"format": "jpeg", "source": {"bytes": jpeg}}}, {"text": "Process this page."}]}])
            u = r["usage"]; return dict(id=i, text="".join(x.get("text", "") for x in r["output"]["message"]["content"]), in_tok=u["inputTokens"], out_tok=u["outputTokens"], cost=(u["inputTokens"] * PRICE[0] + u["outputTokens"] * PRICE[1]) / 1e6, finish=r.get("stopReason"))
        except Exception as e: err = str(e)[:150]; time.sleep(4 * (k + 1))
    return dict(id=i, error=err)
def plan(n):
    ids, avail = pick(n); print("available by form", avail)
    s = render(ids[:15]); rt = client(); res = [label(rt, i) for i in s]; good = [r for r in res if "cost" in r]
    per = sum(r["cost"] for r in good) / max(1, len(good)); est = per * n
    print(f"sample {len(good)}/{len(s)} per page USD {per:.4f} -> estimate for {n}: USD {est:.1f} (cap {CAP})")
    json.dump(dict(ids=ids, per_page=per, estimate=est, avail=avail, n=n), open(f"{D}/plan.json", "w"))
    with open(f"{D}/sonnet.jsonl", "a") as f:
        for r in good: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    if est > CAP: print("ESTIMATE OVER CAP -- STOP"); sys.exit(2)
def run():
    from concurrent.futures import ThreadPoolExecutor
    P = json.load(open(f"{D}/plan.json")); done = {json.loads(l)["id"] for l in open(f"{D}/sonnet.jsonl") if "cost" in json.loads(l)} if os.path.exists(f"{D}/sonnet.jsonl") else set()
    todo = [i for i in P["ids"] if i not in done]; spent = sum(json.loads(l).get("cost", 0) for l in open(f"{D}/sonnet.jsonl")) if os.path.exists(f"{D}/sonnet.jsonl") else 0.0
    print("todo", len(todo), "spent so far", round(spent, 2), flush=True); rt = client(); lock = threading.Lock(); st = dict(spent=spent, n=0)
    def one(chunk):
        for i in render(chunk):
            if st["spent"] > CAP: return
            r = label(rt, i)
            with lock:
                st["spent"] += r.get("cost", 0); st["n"] += 1
                open(f"{D}/sonnet.jsonl", "a").write(json.dumps(r, ensure_ascii=False) + "\n")
                if st["n"] % 100 == 0: print("done", st["n"], "spent", round(st["spent"], 2), flush=True)
    byf = collections.defaultdict(list)
    for i in todo: byf[L.sha(i)].append(i)
    with ThreadPoolExecutor(int(os.environ.get("RB_THREADS", "6"))) as ex: list(ex.map(one, list(byf.values())))
    print("finished", st)
if __name__ == "__main__": plan(int(sys.argv[2])) if sys.argv[1] == "plan" else run()
