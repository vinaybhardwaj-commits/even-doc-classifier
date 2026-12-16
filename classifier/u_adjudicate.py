"""Opus (Bedrock) referee for uploads where both readers agree with each other but not with the Firestore label.
Blind: sees the image and two candidate classes in random order. Also returns a short generic description to find class gaps."""
import json, os, sys, random, time, argparse
from concurrent.futures import ThreadPoolExecutor
import boto3
try: from classifier.aws_federation import session as _bsess
except ImportError: from aws_federation import session as _bsess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from v3_readers import l1_prompt, shrink
ap = argparse.ArgumentParser(); ap.add_argument("pngdir"); ap.add_argument("todo"); ap.add_argument("out"); ap.add_argument("--workers", type=int, default=10); a = ap.parse_args()
prompt, codes = l1_prompt()
rt = _bsess(profile_name="bedrock").client("bedrock-runtime", region_name="ap-south-1")
system = [{"text": prompt + "\nTwo labels disagree on this document. Choose the better one, or a better class from the list."}, {"cachePoint": {"type": "default"}}]
todo = [json.loads(l) for l in open(a.todo)]
done = {json.loads(l)["id"] for l in open(a.out) if "error" not in l} if os.path.exists(a.out) else set()
def one(t):
    if t["id"] in done: return None
    c = [t["label"], t["reading"]]; random.Random(t["id"]).shuffle(c)
    fn = next((os.path.join(a.pngdir, t["id"] + e) for e in (".png", ".jpg") if os.path.exists(os.path.join(a.pngdir, t["id"] + e))), None)
    if not fn: return {"id": t["id"], "error": "no image"}
    fmt = "jpeg" if fn.endswith(".jpg") else "png"
    png = open(fn, "rb").read()
    if fmt == "png": png = shrink(png)
    for k in range(4):
        try:
            r = rt.converse(modelId="global.anthropic.claude-opus-5-5", system=system,
                messages=[{"role": "user", "content": [{"image": {"format": fmt, "source": {"bytes": png}}},
                    {"text": f"candidate A: {c[0]}\ncandidate B: {c[1]}\nReply with only the JSON object, no other words: "
                             '{"form_code": "<class>", "what_is_it": "<generic description, max 8 words, no names or numbers>"}'}]}],
                inferenceConfig={"maxTokens": 300})
            x = next(b["text"] for b in r["output"]["message"]["content"] if "text" in b); j = json.loads(x[x.find("{"): x.rfind("}") + 1])
            return {"id": t["id"], "form_code": j.get("form_code"), "what_is_it": j.get("what_is_it", "")[:80], "label": t["label"], "reading": t["reading"], "ftype": t.get("ftype")}
        except Exception as e:
            err = str(e)[:150]; time.sleep(4 * (k + 1))
    return {"id": t["id"], "error": err}
with ThreadPoolExecutor(a.workers) as ex, open(a.out, "a") as f:
    for r in ex.map(one, todo):
        if r: f.write(json.dumps(r) + "\n"); f.flush()
print("DONE")
