"""Turn clusters into catalogue PROPOSALS with Opus 5.5 on Bedrock. Never edits taxonomy/form_catalogue.csv.
Cost rules: system = fixed instructions + catalogue + cachePoint (last system item), byte-identical every call, no ttl."""
import csv, json, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flag import CAT_CSV

MODEL_ID, REGION, SESSION = "global.anthropic.claude-opus-5-5", "ap-south-1", "form-novelty"
PROFILE = os.environ.get("AWS_PROFILE", "form-novelty")
MAX_SAMPLES = 5
MAX_TOKENS = 2500   # real replies run ~850-1000 tokens; 700 truncated 4 clusters
# ASSUMED list prices, USD per million tokens (not read from AWS): adjust if the rate card differs.
PRICE = {"in": 5.0, "out": 25.0, "cache_read": 0.5, "cache_write": 6.25}
INSTRUCTIONS = (
    "You maintain the form catalogue of the inpatient paper records of an Indian hospital (Even Hospital, Bengaluru). "
    "You see up to 5 scanned sample pages that the classifier could not place confidently, plus the codes a panel of models guessed. "
    "Decide: (a) the pages really are an existing catalogue form, give existing_code and the reason; or (b) they are a form the catalogue lacks, propose a new entry. "
    "Do NOT force a page into the nearest existing form: pick existing only when the layout and printed content match that form. "
    "Never output patient names, ids, phone numbers or any text read from the patient's entries; describe the blank form only.\n"
    'Reply with only this JSON: {"decision":"existing"|"new","existing_code":"<code or empty>","reason":"<one sentence>",'
    '"new":{"code":"UPPER_SNAKE","title":"<printed form title or best name>","family":"<catalogue family>","l1_class":"<L1 class>",'
    '"pulse_class":"<pulse class>","title_variants":["..."],"untitled_look":"<how it looks without a title>"}}. '
    'For decision existing, "new" is null.\nCurrent catalogue (code | name | family | pulse class | untitled look):\n')


def load_rows():
    rows = [r for r in csv.DictReader(open(CAT_CSV)) if r["form_code"] != "NOT_A_FORM_TITLE"]
    return rows


def system_blocks(rows=None):
    rows = rows if rows is not None else load_rows()
    cat = "\n".join(f"{r['form_code']} | {r['form_name']} | {r['family']} | {r['pulse_class']} | {r['untitled_cues']}" for r in rows)
    return [{"text": INSTRUCTIONS + cat}, {"cachePoint": {"type": "default"}}]


def build_request(images, panel_codes, rows=None):
    """-> converse kwargs. images: list of (bytes, fmt). panel_codes: {code: count}."""
    imgs = images[:MAX_SAMPLES]
    content = [{"image": {"format": f, "source": {"bytes": b}}} for b, f in imgs]
    content.append({"text": f"{len(imgs)} sample page(s) of one cluster. Panel guesses (code: votes): " +
                    json.dumps(panel_codes, sort_keys=True) + ". JSON only."})
    return dict(modelId=MODEL_ID, system=system_blocks(rows), messages=[{"role": "user", "content": content}],
                inferenceConfig={"maxTokens": MAX_TOKENS})


def make_client():
    import boto3
    try: from classifier.aws_federation import session as _bsess
    except ImportError: from aws_federation import session as _bsess
    from botocore.config import Config
    return _bsess(profile_name=PROFILE).client("bedrock-runtime", region_name=REGION,
            config=Config(read_timeout=120, retries={"max_attempts": 1}, user_agent_extra=SESSION))


def check_session():
    """Refuse to run unless the STS Arn ends in the session name. Prints nothing secret."""
    import boto3
    try: from classifier.aws_federation import session as _bsess
    except ImportError: from aws_federation import session as _bsess
    arn = _bsess(profile_name=PROFILE).client("sts", region_name=REGION).get_caller_identity()["Arn"]
    if not arn.endswith("/" + SESSION): raise SystemExit(f"session mismatch: Arn ends '{arn.split('/')[-1]}', need '{SESSION}'. Stopping.")
    return arn


def parse(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m: raise ValueError("no json")
    j = json.loads(m.group(0))
    if j.get("decision") not in ("existing", "new"): raise ValueError("bad decision")
    return j


def propose(client, images, panel_codes, rows=None, retries=3, sleep=time.sleep):
    """-> (proposal dict, usage dict). Retries on bad JSON / transient errors."""
    err = None
    for k in range(retries):
        try:
            r = client.converse(**build_request(images, panel_codes, rows))
            if r.get("stopReason") == "max_tokens":   # truncated: an identical retry would truncate again and be billed again
                return {"decision": "error", "reason": f"max_tokens at {MAX_TOKENS}"}, r.get("usage", {})
            txt = next((x["text"] for x in r["output"]["message"]["content"] if "text" in x), "")
            return parse(txt), r.get("usage", {})
        except Exception as e: err = str(e)[:120]; sleep(3 * (k + 1))
    return {"decision": "error", "reason": err}, {}


def cost(usage_list):
    t = {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0}
    for u in usage_list:
        t["in"] += u.get("inputTokens", 0); t["out"] += u.get("outputTokens", 0)
        t["cache_read"] += u.get("cacheReadInputTokens", 0); t["cache_write"] += u.get("cacheWriteInputTokens", 0)
    t["usd"] = round(sum(t[k] * PRICE[k] for k in PRICE) / 1e6, 4)
    return t


PROPOSAL_COLS = ["cluster", "n_pages", "decision", "existing_code", "reason", "code", "title", "family", "l1_class", "pulse_class", "title_variants", "untitled_look"]


def proposal_row(cid, n, p):
    nw = p.get("new") or {}
    return {"cluster": cid, "n_pages": n, "decision": p.get("decision"), "existing_code": p.get("existing_code", ""), "reason": p.get("reason", ""),
            "code": nw.get("code", ""), "title": nw.get("title", ""), "family": nw.get("family", ""), "l1_class": nw.get("l1_class", ""),
            "pulse_class": nw.get("pulse_class", ""), "title_variants": " | ".join(nw.get("title_variants") or []), "untitled_look": nw.get("untitled_look", "")}


def cache_check(client, images, panel_codes, n=3):
    """3 calls back to back; returns usage list. cacheReadInputTokens should be ~ system size from call 2."""
    return [propose(client, images, panel_codes, retries=1)[1] for _ in range(n)]


def main(dev_dir, out_dir, cache_only=False):
    import cluster, flag
    check_session()
    pages = flag.run(dev_dir, out_dir)
    fl = [p for p in pages if p["reasons"]]
    cl = cluster.cluster(fl); by = {p["id"]: p for p in pages}
    def imgs(ids): return [(open(os.path.join(dev_dir, "pages", i + ".png"), "rb").read(), "png") for i in ids[:MAX_SAMPLES]]
    def codes(ids):
        c = {}
        for i in ids:
            for v in by[i]["votes"].values(): c[v] = c.get(v, 0) + 1
        return c
    client = make_client()
    first = next(iter(cl.values()))
    us = cache_check(client, imgs(first), codes(first))
    print("cache check usage:", json.dumps(us))
    if len(us) < 3 or not us[1].get("cacheReadInputTokens"): raise SystemExit("cacheReadInputTokens is 0 from call 2: stopping.")
    if cache_only: return
    os.makedirs(out_dir, exist_ok=True)
    allu, rows = list(us), []
    for cid, ids in cl.items():
        p, u = propose(client, imgs(ids), codes(ids)); allu.append(u); rows.append(proposal_row(cid, len(ids), p))
    cmap = {i: c for c, ids in cl.items() for i in ids}
    with open(os.path.join(out_dir, "novelty_report.jsonl"), "w") as f:
        for p in pages: f.write(json.dumps({"id": p["id"], "reason": p["reasons"], "cluster": cmap.get(p["id"])}) + "\n")
    with open(os.path.join(out_dir, "catalogue_proposals.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, PROPOSAL_COLS); w.writeheader(); w.writerows(rows)
    print(json.dumps({"flagged": len(fl), "clusters": len(cl), "decisions": {d: sum(r["decision"] == d for r in rows) for d in ("existing", "new", "error")}, "cost": cost(allu)}))


if __name__ == "__main__":
    d = os.path.expanduser("~/mrd_dev/novdev")
    main(d, os.path.join(d, "out"), cache_only="--cache-only" in sys.argv)
