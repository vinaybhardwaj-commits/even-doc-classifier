"""Baseline document-type classifier eval on vendor-labelled EHRC scans (Vertex, asia-south1).
Label = vendor's document type from the file name, mapped to the 78-code taxonomy."""
import json, io, random, csv, sys, time, collections, threading
from concurrent.futures import ThreadPoolExecutor
from google.cloud import storage
from pypdf import PdfReader, PdfWriter
from google import genai
from google.genai import types
MODEL = sys.argv[1] if len(sys.argv) > 1 else "gemini-3.5-flash"
PER_CLASS, MIN_CLASS, PAGES = 20, 8, 3
EXCLUDE = {"MRD_SCANNED_PAGE", "NON_PATIENT_ARTIFACT", "OTHER", "MISCELLANEOUS_RECORD", "BLANK_TEMPLATE", "UNMATCHED"}
tax = list(csv.DictReader(open("kit/doc_type_taxonomy.csv")))
codes = [t["canonical_code"] for t in tax if t["canonical_code"] not in ("MRD_SCANNED_PAGE", "NON_PATIENT_ARTIFACT")]
menu = "\n".join(f"{t['canonical_code']}: {t['display_name']} (family {t['family']})" for t in tax if t["canonical_code"] in codes)
rows = [json.loads(l) for l in open("dataset/labels.jsonl")]
by = collections.defaultdict(list)
for r in rows:
    if r["label"] not in EXCLUDE: by[r["label"]].append(r)
rnd = random.Random(7); sample = []
for lab, rs in by.items():
    if len(rs) < MIN_CLASS: continue
    rnd.shuffle(rs); seen = set(); pick = []
    for r in rs:                      # one file per patient first, for spread
        if r["group"] not in seen: pick.append(r); seen.add(r["group"])
        if len(pick) == PER_CLASS: break
    for r in rs:
        if len(pick) >= PER_CLASS: break
        if r not in pick: pick.append(r)
    sample += pick
print(f"{MODEL}: {len(sample)} docs across {len({s['label'] for s in sample})} classes", flush=True)
bucket = storage.Client(project="clinical-infra").bucket("clinical-infra-mrd-drive-mirror")
client = genai.Client(vertexai=True, project="clinical-infra", location="asia-south1")
PROMPT = ("You classify scanned paper records from an Indian hospital's inpatient medical records department. "
          "The PDF holds the first pages of one scanned document. Choose the single code that best describes the document "
          "from this list:\n" + menu + "\nReturn JSON only. Do not repeat any patient name or identifier.")
schema = {"type": "OBJECT", "properties": {"doc_type": {"type": "STRING", "enum": codes},
          "second_choice": {"type": "STRING", "enum": codes}, "confidence": {"type": "NUMBER"}},
          "required": ["doc_type", "second_choice", "confidence"]}
out = open(f"dataset/pred_{MODEL}.jsonl", "w"); lock = threading.Lock()
def run(r):
    for a in range(3):
        try:
            data = bucket.blob(r["object"]).download_as_bytes()
            rd = PdfReader(io.BytesIO(data)); w = PdfWriter()
            for p in rd.pages[:PAGES]: w.add_page(p)
            buf = io.BytesIO(); w.write(buf)
            resp = client.models.generate_content(model=MODEL, contents=[types.Part.from_bytes(data=buf.getvalue(), mime_type="application/pdf"), PROMPT],
                config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=schema, temperature=0))
            p = json.loads(resp.text)
            rec = {**{k: r[k] for k in ("sha256", "label", "group", "area")}, "pages": len(rd.pages), **p}
            with lock: out.write(json.dumps(rec) + "\n"); out.flush()
            return rec
        except Exception as e:
            err = repr(e)[:200]; time.sleep(4 * (a + 1))
    with lock: out.write(json.dumps({"sha256": r["sha256"], "label": r["label"], "error": err}) + "\n"); out.flush()
with ThreadPoolExecutor(8) as ex: res = list(ex.map(run, sample))
ok = [x for x in res if x and "doc_type" in x]
acc = sum(x["doc_type"] == x["label"] for x in ok) / len(ok)
top2 = sum(x["label"] in (x["doc_type"], x["second_choice"]) for x in ok) / len(ok)
print(f"done {len(ok)}/{len(sample)} top1 {acc:.3f} top2 {top2:.3f}", flush=True)
