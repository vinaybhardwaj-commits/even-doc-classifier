"""Agent adjudicator for pages where Sonnet and Gemini disagree: Claude Opus (Bedrock) sees the page,
both candidate codes (blind to which model proposed which) and the full catalogue, and makes the final call.
No human review queue: per Dr Vinay (9 Dec 2026) a small residual error is accepted."""
import json, os, sys, csv, time, random, argparse
from concurrent.futures import ThreadPoolExecutor
import boto3
try: from classifier.aws_federation import session as _bsess
except ImportError: from aws_federation import session as _bsess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from v3_readers import catalogue_prompt, shrink
MERGE = {"ADVICE_ON_DISCHARGE": "DISCHARGE_SUMMARY"}
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("pngdir"); ap.add_argument("sonnet"); ap.add_argument("gemini"); ap.add_argument("out")
    ap.add_argument("--workers", type=int, default=8); a = ap.parse_args()
    L = lambda f: {json.loads(l)["id"]: json.loads(l) for l in open(f) if "error" not in l}
    S, G = L(a.sonnet), L(a.gemini)
    norm = lambda c: MERGE.get(c, c)
    todo = [i for i in S if i in G and norm(S[i]["form_code"]) != norm(G[i]["form_code"])]
    done = {json.loads(l)["id"] for l in open(a.out) if "error" not in l} if os.path.exists(a.out) else set()
    todo = [i for i in todo if i not in done]
    prompt, codes = catalogue_prompt()
    rt = _bsess(profile_name="bedrock").client("bedrock-runtime", region_name="ap-south-1")
    system = [{"text": prompt + "\nTwo readers disagreed on this page. Their candidates are given; choose one of them or a better code from the catalogue."}, {"cachePoint": {"type": "default"}}]
    print(f"adjudicate: {len(todo)} pages ({len(done)} already done)", flush=True)
    def one(i):
        c = [norm(S[i]["form_code"]), norm(G[i]["form_code"])]; random.Random(i).shuffle(c)
        png = shrink(open(os.path.join(a.pngdir, i + ".png"), "rb").read())
        for k in range(4):
            try:
                r = rt.converse(modelId="global.anthropic.claude-opus-5-5", system=system,
                    messages=[{"role": "user", "content": [{"image": {"format": "png", "source": {"bytes": png}}},
                              {"text": f"candidate A: {c[0]}\ncandidate B: {c[1]}\nReply with only the JSON object, no other words: {{\"form_code\": \"<code>\", \"blank\": true|false}}"}]}],
                    inferenceConfig={"maxTokens": 500})
                t = next(b["text"] for b in r["output"]["message"]["content"] if "text" in b); j = json.loads(t[t.find("{"): t.rfind("}") + 1])
                code = norm(j.get("form_code", ""))
                return {"id": i, "form_code": code if code in codes or code == "DISCHARGE_SUMMARY" else "INVALID:" + code[:40],
                        "blank": bool(j.get("blank")), "sonnet": norm(S[i]["form_code"]), "gemini": norm(G[i]["form_code"]), "resolved_by": "opus_adjudicator"}
            except Exception as e:
                err = str(e)[:160]; time.sleep(4 * (k + 1))
        return {"id": i, "error": err}
    with ThreadPoolExecutor(a.workers) as ex, open(a.out, "a") as f:
        for n, r in enumerate(ex.map(one, todo), 1):
            f.write(json.dumps(r) + "\n"); f.flush()
            if n % 100 == 0: print(f"adjudicate {n}/{len(todo)}", flush=True)
    print("DONE adjudicate", flush=True)
if __name__ == "__main__": main()
