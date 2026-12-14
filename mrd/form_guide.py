"""Build taxonomy/form_guide.json: generic visual description per doc type from TRAIN docs only."""
import json, sys, time, random, collections, os
from concurrent.futures import ThreadPoolExecutor
from google.genai import types
import v2_common as c
MODEL = "gemini-3.5-flash"
BUNDLES = {"CLINICAL_NOTES", "ADMINISTRATIVE_RECORD", "PERSONAL_INFO"}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "taxonomy", "form_guide.json")
bucket, client = c.clients()
disp = {t["canonical_code"]: t["display_name"] for t in c.taxonomy()}
SAFE = "Never output any patient name, number, date of birth, UHID, phone number, address or other identifier; describe only the generic form."

def gen(parts, schema=None):
    for a in range(4):
        try:
            cfg = dict(temperature=0)
            r = client.models.generate_content(model=MODEL, contents=parts, config=types.GenerateContentConfig(**cfg))
            return r.text.strip()
        except Exception as e:
            err = repr(e)[:150]; time.sleep(4 * (a + 1))
    return None

def describe(args):
    code, row = args; bundle = code in BUNDLES or code.startswith("ER_")
    try:
        data = bucket.blob(row["object"]).download_as_bytes()
        pdf, _ = c.slice_pdf(data, 0, 6 if bundle else 1)
    except Exception:
        return None
    if bundle:
        q = (f"These are the first pages of a scanned hospital record filed under '{code}' ({disp[code]}). The vendor label names a bundle that may contain several kinds of forms. "
             "List in under 70 words the distinct page kinds you see (by printed title) and how each looks (header text, layout, printed vs handwritten). " + SAFE)
    else:
        q = (f"This is the first page of a scanned hospital form filed as '{code}' ({disp[code]}). In under 50 words describe how this form looks: printed title words, header/logo text, "
             "layout (tables, boxes, grids), characteristic fields, handwritten vs printed. " + SAFE)
    return gen([types.Part.from_bytes(data=pdf, mime_type="application/pdf"), q])

by = collections.defaultdict(list)
for r in c.train_rows(): by[r["label"]].append(r)
rnd = random.Random(11); jobs = []
for code, rs in by.items():
    if len(rs) < 1: continue
    rnd.shuffle(rs); jobs += [(code, r) for r in rs[:5]]
with ThreadPoolExecutor(8) as ex: res = list(ex.map(describe, jobs))
desc = collections.defaultdict(list)
for (code, _), d in zip(jobs, res):
    if d: desc[code].append(d)
def merge(code):
    bundle = code in BUNDLES or code.startswith("ER_")
    extra = " This is a vendor bundle label: state which page kinds such files contain." if bundle else ""
    q = (f"Merge these independent descriptions of the scanned hospital form type '{code}' ({disp[code]}) into ONE guide entry of at most 80 words that would help a classifier recognise it "
         f"(printed title words, header text, layout, characteristic fields, handwritten vs printed).{extra} {SAFE}\n\n" + "\n---\n".join(desc[code]))
    return code, gen([q])
with ThreadPoolExecutor(8) as ex: guide = dict(ex.map(merge, list(desc)))
guide = {k: v for k, v in guide.items() if v}
os.makedirs(os.path.dirname(OUT), exist_ok=True)
json.dump(guide, open(OUT, "w"), indent=1, sort_keys=True)
print(f"guide entries {len(guide)} of {len(by)} train codes; descs {sum(len(v) for v in desc.values())}/{len(jobs)}")
