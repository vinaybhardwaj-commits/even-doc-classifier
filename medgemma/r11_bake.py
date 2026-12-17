"""R11 Step A: run Bedrock readers over the sample, and score any reader's outputs.
  python medgemma/r11_bake.py bedrock <name> <modelId> [region]   -> ~/rcr/r11/out/<name>.jsonl  (id, text, in_tok, out_tok, latency_s)
  python medgemma/r11_bake.py score                                -> table (CER hw, CER kn, drug hit-rate) over every out/*.jsonl
Pages go only to our Bedrock account / our Modal. Output PHI stays off-repo."""
import os, sys, json, io, time, glob, re
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from concurrent.futures import ThreadPoolExecutor
from PIL import Image
from classifier.ocr.engines import TRANSCRIBE_PROMPT
from classifier.ocr import metrics as M
O = os.path.expanduser("~/rcr/r11"); S = json.load(open(f"{O}/sample.json"))
ALL = S["hw"] + S["kn"]
def jpeg(pid, maxside=2200):
    im = Image.open(f"{O}/img/{pid}.png").convert("RGB"); im.thumbnail((maxside, maxside)); b = io.BytesIO(); im.save(b, "JPEG", quality=88); return b.getvalue()
def bedrock(name, model, region="ap-south-1"):
    os.environ.setdefault("AWS_CONFIG_FILE", os.path.expanduser("~/rcr/aws_config"))
    import boto3; rt = boto3.Session(profile_name="bedrock").client("bedrock-runtime", region_name=region)
    path = f"{O}/out/{name}.jsonl"; done = {json.loads(l)["id"] for l in open(path)} if os.path.exists(path) else set()
    def one(r):
        t0 = time.time(); err = None
        for k in range(3):
            try:
                x = rt.converse(modelId=model, system=[{"text": TRANSCRIBE_PROMPT}], inferenceConfig={"maxTokens": 6000, "temperature": 0},
                    messages=[{"role": "user", "content": [{"image": {"format": "jpeg", "source": {"bytes": jpeg(r["id"])}}}, {"text": "Process this page."}]}])
                u = x.get("usage", {}); return dict(id=r["id"], text="".join(c.get("text", "") for c in x["output"]["message"]["content"]), in_tok=u.get("inputTokens"), out_tok=u.get("outputTokens"), latency_s=time.time() - t0)
            except Exception as e: err = str(e)[:300]; time.sleep(3 * (k + 1))
        return dict(id=r["id"], error=err)
    t0 = time.time()
    with ThreadPoolExecutor(6) as ex, open(path, "a") as f:
        for o in ex.map(one, [r for r in ALL if r["id"] not in done]): f.write(json.dumps(o, ensure_ascii=False) + "\n"); f.flush()
    print(name, "wall_s", round(time.time() - t0), "errors", sum(1 for l in open(path) if '"error"' in l))
def drugs(r):
    out = []
    for m in (r.get("drugs") or []):
        n = m.get("name") if isinstance(m, dict) else m
        if isinstance(n, str) and len(n.strip()) > 2: out.append(M.norm(n))
    return out
def drug_hit(hyp, ref_drugs):
    from rapidfuzz import fuzz
    h = M.norm(hyp)
    if not ref_drugs: return None
    return sum(1 for d in ref_drugs if d in h or fuzz.partial_ratio(d, h) >= 88) / len(ref_drugs)
def clean(t):
    """strip HTML/markdown markup that layout-OCR models emit (tags, table pipes kept as text) so CER compares text only"""
    t = re.sub(r"<[^>]+>", " ", t or ""); t = re.sub(r"[#*`]+", "", t); return t
def score():
    import statistics as st
    ref = {r["id"]: r for r in ALL}; rows = []
    for f in sorted(glob.glob(f"{O}/out/*.jsonl")):
        out = {}
        for l in open(f):
            d = json.loads(l); 
            if "text" in d: out[d["id"]] = clean(d["text"])
        hw = [M.cer(out.get(r["id"], ""), r["ref"]) for r in S["hw"]]
        kn = [c for c in (M.kannada_cer(out.get(r["id"], ""), r["ref"]) for r in S["kn"]) if c is not None]
        dr = [x for x in (drug_hit(out.get(r["id"], ""), drugs(r)) for r in S["hw"]) if x is not None]
        n = sum(1 for r in S["hw"] if r["id"] in out)
        rows.append((os.path.basename(f)[:-6], n, st.median(hw) * 100, st.mean(hw) * 100, st.median(kn) * 100 if kn else float("nan"), 100 * st.mean(dr) if dr else float("nan"), len(dr), 100 * sum(1 for c in hw if c > 1) / len(hw)))
    print(f"{'model':28s} hwN  hwCERmed hwCERmean knCERmed drug%(n) loop%(CER>100)")
    for r in sorted(rows, key=lambda x: x[2]): print(f"{r[0]:28s} {r[1]:3d}  {r[2]:7.1f}  {r[3]:7.1f}  {r[4]:7.1f}  {r[5]:5.1f}({r[6]}) {r[7]:5.1f}")
if __name__ == "__main__":
    if sys.argv[1] == "bedrock": bedrock(*sys.argv[2:5])
    else: score()
