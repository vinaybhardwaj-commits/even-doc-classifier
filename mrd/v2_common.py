"""Shared helpers for classifier v2: data paths, split, taxonomy, Vertex client."""
import json, csv, io, os, collections, random
H = os.path.expanduser("~/mrd")
TAXONOMY = os.environ.get("MRD_TAXONOMY", os.path.expanduser("~/code/even-mrd/taxonomy/doc_type_taxonomy.csv"))
GUIDE_PATH = os.environ.get("MRD_GUIDE", os.path.expanduser("~/code/even-mrd/taxonomy/form_guide.json"))
EXCLUDE = {"MRD_SCANNED_PAGE", "NON_PATIENT_ARTIFACT", "OTHER", "MISCELLANEOUS_RECORD", "BLANK_TEMPLATE", "UNMATCHED"}
# group = patient UHID (label.py); "?" = no UHID in path, not a patient
BUCKET_GROUPS = {"?"}
BUCKET, PROJECT, LOC = "clinical-infra-mrd-drive-mirror", "clinical-infra", "asia-south1"

def taxonomy():
    return list(csv.DictReader(open(TAXONOMY)))

def codes():
    return [t["canonical_code"] for t in taxonomy() if t["canonical_code"] not in ("MRD_SCANNED_PAGE", "NON_PATIENT_ARTIFACT")]

def labels():
    return [json.loads(l) for l in open(f"{H}/dataset/labels.jsonl")]

def test_rows():
    """v1 test rows (675, 669 unique shas) with group refreshed from the regenerated labels.jsonl (v1 file carries the old buggy group)."""
    g = {r["sha256"]: r["group"] for r in labels()}
    return [{**t, "group": g.get(t["sha256"], t["group"])} for t in (json.loads(l) for l in open(f"{H}/dataset/pred_gemini-3.5-flash.jsonl"))]

def train_rows():
    test = test_rows(); ts = {t["sha256"] for t in test}; tg = {t["group"] for t in test} - BUCKET_GROUPS
    return [r for r in labels() if r["label"] not in EXCLUDE and r["sha256"] not in ts and r["group"] not in tg]

def clients():
    from google.cloud import storage
    from google import genai
    return (storage.Client(project=PROJECT).bucket(BUCKET), genai.Client(vertexai=True, project=PROJECT, location=LOC))

def slice_pdf(data, start, end):
    from pypdf import PdfReader, PdfWriter
    rd = PdfReader(io.BytesIO(data)); w = PdfWriter()
    for p in rd.pages[start:end]: w.add_page(p)
    b = io.BytesIO(); w.write(b); return b.getvalue(), len(rd.pages)

def norm_title(t):
    import re
    t = (t or "").upper(); t = re.sub(r"[^A-Z &/]", " ", t); return re.sub(r"\s+", " ", t).strip()

def load_title_map(path=None):
    """normalised title -> code, only unambiguous entries (title_map.csv) plus manual entries (title_manual.csv always wins)."""
    d = os.path.expanduser("~/code/even-mrd/taxonomy"); m = {}
    for r in csv.DictReader(open(path or os.environ.get("MRD_TITLE_MAP", f"{d}/title_map.csv"))):
        if r["ambiguous"] == "0": m[r["normalised_title"]] = r["code"]
    mp = os.environ.get("MRD_TITLE_MANUAL", f"{d}/title_manual.csv")
    if os.path.exists(mp):
        for r in csv.DictReader(open(mp)): m[r["normalised_title"]] = r["code"]
    return m

def final_type(title, model_type, tmap):
    """Title override: an unambiguous printed-title mapping beats the model type (model_type is kept separately)."""
    return tmap.get(norm_title(title), model_type)
