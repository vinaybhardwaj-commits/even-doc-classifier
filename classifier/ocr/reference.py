"""Adjudicated reference: two strongest engines (lowest mean CER vs. the other engines' consensus) -> Opus reconciles against the image."""
import os, sys, json
from .common import *
from . import engines, metrics
from .bench import sample_ids, run

RECONCILE = ("You are adjudicating OCR of a scanned hospital page. Two engines transcribed it (A and B); they may disagree. "
 "Look at the image and produce the single most accurate transcription, same format as the inputs (reading order, table rows one per line with ' | ', checkboxes [x]/[ ], Kannada kept in script, [illegible] for unreadable). "
 'Reply with only JSON: {"text": "<transcription>", "disagreements": <integer count of places where A and B differed and you had to choose>}.')

def load(engine, task="text"):
    return {r["id"]: r for r in read_jsonl(os.path.join(WORK, "out", f"{engine}.{task}.jsonl")) if "error" not in r}

def strongest_two(names):
    outs = {n: load(n) for n in names}; ids = set.intersection(*[set(o) for o in outs.values()])
    score = {}
    for n in names:
        vs = [metrics.cer(outs[n][i]["text"], outs[m][i]["text"]) for i in ids for m in names if m != n]
        score[n] = sum(vs) / max(1, len(vs))
    return sorted(names, key=score.get)[:2], score

def reconcile_one(rt, jpeg, a, b, model="global.anthropic.claude-opus-5-5"):
    r = rt.converse(modelId=model, system=[{"text": RECONCILE}, {"cachePoint": {"type": "default"}}], inferenceConfig={"maxTokens": 10000},
        messages=[{"role": "user", "content": [{"image": {"format": "jpeg", "source": {"bytes": jpeg}}}, {"text": f"=== A ===\n{a}\n=== B ===\n{b}"}]}])
    u = r["usage"]; text = "".join(x.get("text", "") for x in r["output"]["message"]["content"])
    j = metrics.parse_json(text) or {}
    return {"text": j.get("text") or text, "disagreements": j.get("disagreements"), "in_tok": u["inputTokens"], "out_tok": u["outputTokens"]}

def build(names, workers=6, rt=None, loader=page_jpeg):
    from concurrent.futures import ThreadPoolExecutor
    (n1, n2), score = strongest_two(names); a, b = load(n1), load(n2)
    ids = [i for i, _ in sample_ids() if i in a and i in b]
    dis = {i: metrics.cer(a[i]["text"], b[i]["text"]) for i in ids}
    json.dump({"engines": [n1, n2], "consensus_cer": score, "pair_cer": dis}, open(os.path.join(WORK, "reference_meta.json"), "w"))
    open(os.path.join(WORK, "spotcheck_40.txt"), "w").write("\n".join(sorted(ids, key=lambda i: -dis[i])[:40]) + "\n")
    if rt is None:
        import boto3
        try: from classifier.aws_federation import session as _bsess
        except ImportError: from aws_federation import session as _bsess
        rt = _bsess(profile_name="bedrock").client("bedrock-runtime", region_name="ap-south-1")
    out = os.path.join(WORK, "out", "reference.jsonl"); done = {r["id"] for r in read_jsonl(out)}
    def one(i):
        for k in range(3):
            try: return {"id": i, **reconcile_one(rt, loader(i), a[i]["text"], b[i]["text"])}
            except Exception as e: err = str(e)[:150]
        return {"id": i, "error": err}
    with ThreadPoolExecutor(workers) as ex, open(out, "a") as f:
        for r in ex.map(one, [i for i in ids if i not in done]): f.write(json.dumps(r, ensure_ascii=False) + "\n"); f.flush()
    return (n1, n2)

if __name__ == "__main__":
    print("reference from", build(sys.argv[1:] or engines.ENGINE_NAMES))
