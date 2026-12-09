"""Gold labelling via Bedrock Claude (runs on the Mac Mini; India inference profiles). One PDF page per call.
  step1: python gold_label.py label     -> gold/opus.jsonl      (Opus 5; sees ONLY the page + taxonomy codes/display names)
  step2: python gold_label.py tiebreak  -> gold/sonnet.jsonl    (Sonnet 5; sees the page and two candidate codes in random order)
Taxonomy at ~/mrd/gold/taxonomy.csv; step2 also reads ~/mrd/gold/tiebreak_in.jsonl: {id, a, b} candidates (no model attribution)."""
import boto3, csv, json, os, sys, time, re, random, threading
from concurrent.futures import ThreadPoolExecutor
G = os.path.expanduser("~/mrd/gold"); step = sys.argv[1]
tax = [t for t in csv.DictReader(open(f"{G}/taxonomy.csv")) if t["canonical_code"] not in ("MRD_SCANNED_PAGE", "NON_PATIENT_ARTIFACT")]
disp = {t["canonical_code"]: t["display_name"] for t in tax}; menu = "\n".join(f"{k}: {v}" for k, v in disp.items())
cl = boto3.Session(profile_name="bedrock", region_name="ap-south-1").client("bedrock-runtime", config=boto3.session.Config(read_timeout=180, retries={"max_attempts": 2}))
SAFE = "Do not include any patient name, number, date or other identifier in your answer."
def call(model, pid, text):
    pdf = open(f"{G}/pages/{pid}.pdf", "rb").read(); err = ""
    for a in range(6):
        try:
            r = cl.converse(modelId=model, messages=[{"role": "user", "content": [{"document": {"format": "pdf", "name": "page", "source": {"bytes": pdf}}}, {"text": text}]}],
                            inferenceConfig={"maxTokens": 400})
            t = r["output"]["message"]["content"][0]["text"]; m = re.search(r"\{.*\}", t, re.S); return json.loads(m.group(0)), ""
        except Exception as e:
            err = repr(e)[:200]; time.sleep(min(40, 3 * (a + 1) ** 2))
    return None, err
def run(rows, fn, out):
    done = {json.loads(l)["id"] for l in open(out)} if os.path.exists(out) else set(); lock = threading.Lock(); f = open(out, "a")
    def w(r):
        if r["id"] in done: return
        res = fn(r)
        with lock: f.write(json.dumps(res) + "\n"); f.flush()
    with ThreadPoolExecutor(4) as ex: list(ex.map(w, rows))
if step == "label":
    ids = sorted(p[:-4] for p in os.listdir(f"{G}/pages") if p.endswith(".pdf"))
    q = ("This is one scanned page from an Indian hospital's paper medical record. Decide which single document type it is, using ONLY this list of codes and display names:\n" + menu +
         "\n\nA page's type is the form printed on it; a continuation sheet takes the type of the form it continues. Use OTHER only if nothing fits. "
         f"Reply with JSON only: {{\"code\": <one code from the list>, \"printed_title\": <the form title as printed, or \"\">, \"reason\": <one short line about the form layout>}}. {SAFE}")
    def fn(r):
        j, e = call("in.anthropic.claude-opus-5", r["id"], q)
        if j and j.get("code") not in disp: j, e = None, f"bad code {j.get('code')}"
        return {"id": r["id"], "model": "in.anthropic.claude-opus-5", **(j or {}), **({"error": e} if not j else {})}
    run([{"id": i} for i in ids], fn, f"{G}/opus.jsonl")
else:
    rows = [json.loads(l) for l in open(f"{G}/tiebreak_in.jsonl")]; rnd = random.Random(11)
    def fn(r):
        a, b = r["a"], r["b"]; pair = [a, b]; rnd.shuffle(pair)
        q = ("This is one scanned page from an Indian hospital's paper medical record. Two reviewers disagree on its document type. Candidate 1: "
             f"{pair[0]} ({disp[pair[0]]}). Candidate 2: {pair[1]} ({disp[pair[1]]}). Look at the page and pick the one that is correct; if neither is right pick the closer one. "
             f"Reply with JSON only: {{\"code\": <exactly one of the two candidate codes>, \"reason\": <one short line>}}. {SAFE}")
        j, e = call("in.anthropic.claude-sonnet-5", r["id"], q)
        if j and j.get("code") not in (a, b): j, e = None, f"bad code {j.get('code')}"
        return {"id": r["id"], "model": "in.anthropic.claude-sonnet-5", "a": a, "b": b, **(j or {}), **({"error": e} if not j else {})}
    run(rows, fn, f"{G}/sonnet.jsonl")
