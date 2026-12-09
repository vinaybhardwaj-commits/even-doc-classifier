"""Shared helpers for classifier v2: data paths, split, taxonomy, Vertex client."""
import json, csv, io, os, collections, random
H = os.path.expanduser("~/mrd")
EXCLUDE = {"MRD_SCANNED_PAGE", "NON_PATIENT_ARTIFACT", "OTHER", "MISCELLANEOUS_RECORD", "BLANK_TEMPLATE", "UNMATCHED"}
# group values that are catch-all buckets, not patients ("2026" holds 6k+ files); same-group exclusion applies to real patient groups only
BUCKET_GROUPS = {"2026", "?"}
BUCKET, PROJECT, LOC = "clinical-infra-mrd-drive-mirror", "clinical-infra", "asia-south1"

def taxonomy():
    return list(csv.DictReader(open(f"{H}/kit/doc_type_taxonomy.csv")))

def codes():
    return [t["canonical_code"] for t in taxonomy() if t["canonical_code"] not in ("MRD_SCANNED_PAGE", "NON_PATIENT_ARTIFACT")]

def labels():
    return [json.loads(l) for l in open(f"{H}/dataset/labels.jsonl")]

def test_rows():
    return [json.loads(l) for l in open(f"{H}/dataset/pred_gemini-3.5-flash.jsonl")]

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
