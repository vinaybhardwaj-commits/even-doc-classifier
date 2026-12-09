"""Mine pages for guide-less codes from the full run (title match first, then agreed model type), up to 5 docs per code,
test docs excluded, and add guide entries the same way as form_guide.py. Lists codes with zero candidates."""
import json, glob, re, collections, random, os, time
from concurrent.futures import ThreadPoolExecutor
from google.genai import types
import v2_common as c
import form_guide_lib as fg
GP = c.GUIDE_PATH; guide = json.load(open(GP)); tax = c.taxonomy(); disp = {t["canonical_code"]: t["display_name"] for t in tax}
SKIP = {"OTHER", "MISCELLANEOUS_RECORD", "BLANK_TEMPLATE", "MRD_SCANNED_PAGE", "NON_PATIENT_ARTIFACT", "UNMATCHED"}
want = [t["canonical_code"] for t in tax if t["canonical_code"] not in guide and t["canonical_code"] not in SKIP]
variants = {}
for t in tax:
    vs = [t["display_name"], t["canonical_code"].replace("_", " ")] + t["vendor_variants_and_typos"].split("|")
    variants[t["canonical_code"]] = [v for v in (c.norm_title(x) for x in vs) if len(v) >= 8 and "IMAGENNNN" not in v]
ts = {t["sha256"] for t in c.test_rows()}
obj = {r["sha256"]: r for r in c.labels()}
rows = [json.loads(l) for f in glob.glob(f"{c.H}/dataset/v2_preds/task-*.jsonl") for l in open(f)]
rows = [r for r in rows if r["sha256"] not in ts]
cand = {k: [] for k in want}
for r in rows:
    t = c.norm_title(r["printed_title"])
    for k in want:
        if t and any(re.search(r"(?<![A-Z])" + re.escape(v) + r"(?![A-Z])", t) for v in variants[k]): cand[k].append((0, r))
        elif r["doc_type_flash"] == k and r["agree"]: cand[k].append((1, r))
rnd = random.Random(3); pick = {}
for k, lst in cand.items():
    rnd.shuffle(lst); lst.sort(key=lambda x: x[0]); seen = set(); out = []
    for pr, r in lst:
        if r["sha256"] in seen: continue
        seen.add(r["sha256"]); out.append((pr, r))
        if len(out) == 5: break
    if out: pick[k] = out
zero = [k for k in want if k not in pick]
print("codes wanted", len(want), "with candidates", len(pick), "ZERO:", zero)
print({k: [p for p, _ in v] for k, v in pick.items()})
bucket = fg.bucket
def desc(args):
    k, (pr, r) = args
    try:
        data = bucket.blob(obj[r["sha256"]]["object"]).download_as_bytes(); pdf, _ = c.slice_pdf(data, r["page"] - 1, r["page"])
    except Exception: return None
    q = (f"This is one scanned hospital page of the form type '{k}' ({disp[k]}). In under 50 words describe how this form looks: printed title words, header/logo text, layout, "
         f"characteristic fields, handwritten vs printed. {fg.SAFE}")
    return fg.gen([types.Part.from_bytes(data=pdf, mime_type="application/pdf"), q])
jobs = [(k, x) for k, v in pick.items() for x in v]
with ThreadPoolExecutor(8) as ex: res = list(ex.map(desc, jobs))
D = collections.defaultdict(list)
for (k, _), d in zip(jobs, res):
    if d: D[k].append(d)
def merge(k):
    q = (f"Merge these descriptions of the scanned hospital form type '{k}' ({disp[k]}) into ONE guide entry of at most 80 words to help a classifier recognise it "
         f"(printed title words, header text, layout, characteristic fields, handwritten vs printed). {fg.SAFE}\n\n" + "\n---\n".join(D[k]))
    return k, fg.gen([q])
with ThreadPoolExecutor(8) as ex: new = {k: v for k, v in ex.map(merge, list(D)) if v}
guide.update(new); json.dump(guide, open(GP, "w"), indent=1, sort_keys=True)
print("added", len(new), "entries; docs per code", {k: len(v) for k, v in D.items()}); print("zero candidates:", zero)
