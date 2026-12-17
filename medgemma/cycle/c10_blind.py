"""C10 step 1b: BLIND page classification on Bedrock (Sonnet 5.5 pass 1, Opus 5.5 pass 2). The request body is a pure function of (page image bytes): fixed system prompt = instructions + the form catalogue (codes, names, cues, title variants), fixed user text, the image. NOTHING from the pipeline (form_code, decided_by, shard, neighbour labels) can reach it:
build_request takes only image bytes, and assert_blind re-checks every request: system text == the template, user text blocks == the constant, exactly one image block.
  python -m cycle.c10_blind run --model sonnet --pages pages.txt --imgs DIR --out out.jsonl [--workers 8] [--cap 130] [--limit N]
Resumable (ids already in out.jsonl are skipped); cost meter in <out>.cost.json (list prices USD/1M: sonnet 3/15, opus 5/25; cache read x0.1, write x1.25); stops cleanly when the lane total (all c10 meters) would pass --cap."""
import argparse, csv, glob, hashlib, json, os, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C
MODELS = {"sonnet": "global.anthropic.claude-sonnet-5-5", "opus": "global.anthropic.claude-opus-5-5"}
PRICE = {"sonnet": (3.0, 15.0), "opus": (5.0, 25.0)}
INSTR = ("You classify ONE scanned page from an Indian hospital inpatient file. Look only at the page image. Choose the single form_code from the catalogue below that this page is. "
         "Many pages carry no printed title: use the layout, the table or field structure, the handwriting or printout style and the content, with the 'cues' column. "
         "Use UNSURE only if no catalogue code fits with reasonable confidence. blank is true only when the page has no filled-in content (an empty printed form, a blank sheet, a separator, a struck-through page).\n"
         'Reply with ONE JSON object and nothing else: {"form_code": "<CODE or UNSURE>", "blank": true|false, "title_text": "<printed title as written, or null>"}\n\nCATALOGUE (code | name | cues for untitled pages | printed title variants):\n')
USER_TEXT = "Classify this page. Reply with the JSON object only."
def catalogue_text(cat_csv=C.CAT_CSV, maxvar=1, varlen=40):
    L = []
    for r in csv.DictReader(open(cat_csv)):
        v = [x.strip()[:varlen] for x in (r.get("title_variants") or "").split("|") if x.strip()][:maxvar]
        L.append(f"{r['form_code']} | {r['form_name']} | {(r.get('untitled_cues') or '').strip()[:140]} | {'; '.join(v)}")
    return "\n".join(L)
def system_text(cat_csv=C.CAT_CSV): return INSTR + catalogue_text(cat_csv)
def template_sha(cat_csv=C.CAT_CSV): return hashlib.sha256(system_text(cat_csv).encode()).hexdigest()
def build_request(image_bytes, model, sys_text=None):
    """ONLY argument besides the model is the image: there is no way to pass a label in"""
    st = sys_text or system_text()
    return dict(modelId=MODELS[model], system=[{"text": st}, {"cachePoint": {"type": "default"}}],
                messages=[{"role": "user", "content": [{"image": {"format": "jpeg", "source": {"bytes": image_bytes}}}, {"text": USER_TEXT}]}],
                inferenceConfig={"maxTokens": 1000})
def assert_blind(req, sys_text=None):
    st = sys_text or system_text()
    assert set(req) == {"modelId", "system", "messages", "inferenceConfig"}, "unexpected request keys: %s" % sorted(req)
    assert [b.get("text") for b in req["system"] if "text" in b] == [st], "system prompt differs from the blind template"
    assert len(req["messages"]) == 1 and req["messages"][0]["role"] == "user"
    c = req["messages"][0]["content"]
    assert [b["text"] for b in c if "text" in b] == [USER_TEXT], "user text differs from the blind constant"
    assert sum("image" in b for b in c) == 1 and len(c) == 2
    return True
def lane_cost(d):
    t = 0.0
    for f in glob.glob(d + "/*.cost.json"):
        try: t += json.load(open(f))["usd"]
        except Exception: pass
    return t
def other_cost(d, mine): return sum(json.load(open(f))["usd"] for f in glob.glob(d + "/*.cost.json") if os.path.abspath(f) != os.path.abspath(mine))
class Meter:
    def __init__(s, path, model):
        s.p, s.m, s.l = path, model, threading.Lock(); s.d = json.load(open(path)) if os.path.exists(path) else dict(usd=0.0, calls=0, inp=0, out=0, cread=0, cwrite=0)
    def add(s, u):
        pi, po = PRICE[s.m]
        with s.l:
            s.d["calls"] += 1; i, o, cr, cw = u.get("inputTokens", 0), u.get("outputTokens", 0), u.get("cacheReadInputTokens", 0), u.get("cacheWriteInputTokens", 0)
            s.d["inp"] += i; s.d["out"] += o; s.d["cread"] += cr; s.d["cwrite"] += cw
            s.d["usd"] += (i * pi + o * po + cr * pi * 0.1 + cw * pi * 1.25) / 1e6
            if s.d["calls"] % 50 == 0: s.save()
    def save(s): json.dump(s.d, open(s.p + ".tmp", "w")); os.replace(s.p + ".tmp", s.p)
def _client():
    import boto3
    from botocore.config import Config
    return boto3.Session(profile_name="bedrock", region_name="us-west-2").client("bedrock-runtime", config=Config(read_timeout=120, retries=dict(max_attempts=6, mode="adaptive")))
def run(model, pages, imgs, out, workers=8, cap=130.0, limit=0):
    from concurrent.futures import ThreadPoolExecutor
    done = {r["id"] for r in C.J(out)} if os.path.exists(out) else set()
    todo = [i for i in pages if i not in done]
    if limit: todo = todo[:limit]
    M = Meter(out + ".cost.json", model); cl = _client(); wl = threading.Lock(); fh = open(out, "a"); st = dict(n=0, fail=0, stop=False); sysT = system_text(); lane = os.path.dirname(os.path.abspath(out))
    def one(i):
        if st["stop"]: return
        if other_cost(lane, M.p) + M.d["usd"] >= cap: st["stop"] = True; return
        p = f"{imgs}/{i}.jpg"
        if not os.path.exists(p): row = dict(id=i, error="no_image")
        else:
            req = build_request(open(p, "rb").read(), model, sysT); assert_blind(req, sysT)
            for k in range(4):
                try:
                    r = cl.converse(**req); M.add(r["usage"]); txt = "".join(b.get("text", "") for b in r["output"]["message"]["content"])
                    j = C.parse_cls(txt); row = dict(id=i, model=model, form_code=j["form_code"], blank=j["blank"], title_text=j["title_text"]) if j else dict(id=i, model=model, error="parse", raw=txt[:200]); break
                except Exception as e:
                    row = dict(id=i, error="api:" + repr(e)[:120]); time.sleep(2 ** k)
        with wl:
            if "error" in row:
                st["fail"] += 1
                if st["fail"] <= 3: print("ERR", row, flush=True)
            else: fh.write(json.dumps(row, ensure_ascii=False) + "\n"); fh.flush()
            st["n"] += 1
            if st["n"] % 200 == 0: print(f"{st['n']}/{len(todo)} fail={st['fail']} usd={M.d['usd']:.2f} lane_usd={lane_cost(lane):.2f}", flush=True)
    with ThreadPoolExecutor(workers) as ex: list(ex.map(one, todo))
    M.save(); print(f"done n={st['n']} fail={st['fail']} stopped={st['stop']} usd={M.d['usd']:.2f}")
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["run", "template"]); ap.add_argument("--model", choices=list(MODELS)); ap.add_argument("--pages"); ap.add_argument("--imgs"); ap.add_argument("--out")
    ap.add_argument("--workers", type=int, default=8); ap.add_argument("--cap", type=float, default=130.0); ap.add_argument("--limit", type=int, default=0); a = ap.parse_args()
    if a.workers > 8: sys.exit("max 8 workers")
    if a.cmd == "template": print(system_text()); return
    pages = [l.strip() for l in open(a.pages) if l.strip()]; run(a.model, pages, os.path.expanduser(a.imgs), os.path.expanduser(a.out), a.workers, a.cap, a.limit)
if __name__ == "__main__": main()
