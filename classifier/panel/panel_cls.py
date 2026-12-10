"""Classification vision panel: each model picks the EHRC catalogue form for the same 200 answer-key pages."""
import sys, os, json, re
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "classifier"))
import panel, v3_readers
TEXT, CODES = v3_readers.catalogue_prompt("forms")
panel.PROMPT = TEXT + '\nReply with only this JSON, no other words: {"form_code": "<code>"}'
def parse(t):
    m = re.search(r"\{.*\}", t or "", re.S)
    if not m: raise ValueError("no json: " + (t or "")[:60])
    c = json.loads(m.group(0)).get("form_code", "")
    return (c if c in CODES else "INVALID:" + c[:40]), False
panel.parse = parse
_orig = panel.run
def run(name, workers=6):
    import glob, time
    from concurrent.futures import ThreadPoolExecutor, as_completed
    out = os.path.join(panel.H, f"cls_{name}.jsonl")
    done = {json.loads(l)["id"] for l in open(out) if '"error"' not in l} if os.path.exists(out) else set()
    call = panel.caller(name); pages = [p for p in sorted(glob.glob(panel.D + "/*.pdf")) if os.path.basename(p)[:-4] not in done]
    def one(p):
        i = os.path.basename(p)[:-4]; b = panel.img(p)
        for k in range(3):
            try: c, _ = parse(call(b)); return {"id": i, "form_code": c}
            except Exception as e: err = str(e)[:120]; time.sleep(3 * (k + 1))
        return {"id": i, "error": err}
    with ThreadPoolExecutor(workers) as ex, open(out, "a") as f:
        for fu in as_completed([ex.submit(one, p) for p in pages]): f.write(json.dumps(fu.result()) + "\n"); f.flush()
    print("DONE", name, flush=True)
if __name__ == "__main__":
    for n in sys.argv[1:]: run(n)
