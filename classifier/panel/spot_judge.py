"""Opus spot-check of one assigned form: is the page really that form? Usage: spot_judge.py <form_code> <ids file> <imgdir> <out>"""
import sys, os, json, time, csv, re
from concurrent.futures import ThreadPoolExecutor, as_completed
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import panel, panel_cls, panel_run_lib
code, idsf, imgdir, out = sys.argv[1:5]
cat = {r["form_code"]: r for r in csv.DictReader(open(os.path.join(panel.H, "..", "taxonomy", "form_catalogue.csv")))}
r = cat[code]
panel.PROMPT = (panel_cls.TEXT + f"\n\nYou are auditing a label. The page was labelled {code}: {r['form_name']} "
    f"(printed titles: {r.get('title_variants','')}; looks like: {r.get('untitled_cues','')}).\n"
    'Decide if that label is right. Reply with only this JSON: {"correct": true|false, "better_code": "<code from the list, or same code>", "what_is_it": "<max 10 words, no names or numbers>"}')
call = panel.caller("opus")
ids = open(idsf).read().split()
def one(i):
    b = panel_run_lib.jpeg(os.path.join(imgdir, i + ".png"))
    for k in range(3):
        try:
            t = call(b); j = json.loads(re.search(r"\{.*\}", t, re.S).group(0)); return {"id": i, **j}
        except Exception as e: err = str(e)[:100]; time.sleep(3)
    return {"id": i, "error": err}
with ThreadPoolExecutor(6) as ex, open(out, "w") as f:
    for fu in as_completed([ex.submit(one, i) for i in ids]): f.write(json.dumps(fu.result()) + "\n")
