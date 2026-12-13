"""Shared pieces of the MedGemma-MRD training cycle (.bc/TRAINING-CYCLE.md): classification-only prompt/schema, exclusions, jsonl helpers. No network, no PHI."""
import csv, json, os, re
HERE = os.path.dirname(os.path.abspath(__file__))
CAT_CSV = os.path.join(HERE, "..", "..", "taxonomy", "form_catalogue.csv")
RCR = os.path.expanduser("~/rcr")
sha = lambda i: i.rsplit("_", 1)[0]
def J(path):
    for l in open(path, errors="ignore"):
        l = l.strip()
        if l.startswith("{"):
            try: yield json.loads(l)
            except Exception: pass
def codes(cat_csv=CAT_CSV):
    """catalogue form codes + UNSURE (the closed vocabulary the classifier may answer with)"""
    return sorted({r["form_code"] for r in csv.DictReader(open(cat_csv))} | {"UNSURE"})
def cls_system(vocab):
    return ("You classify ONE scanned page of an Indian hospital inpatient file. Return ONE JSON object with keys form_code (exactly one value from the list, or UNSURE when the page is not clearly one of them), "
            "blank (true when the page is an unfilled form, empty, a separator or struck through), title_text (the printed title as written, or null). Valid form_code values: " + ",".join(vocab) + ".")
def cls_schema(vocab):
    return {"type": "object", "required": ["form_code", "blank", "title_text"], "additionalProperties": False,
            "properties": {"form_code": {"enum": list(vocab)}, "blank": {"type": "boolean"}, "title_text": {"type": ["string", "null"]}}}
def parse_cls(text, vocab=None):
    """model reply -> {form_code, blank, title_text} or None; form_code outside the vocabulary becomes UNSURE-invalid (None)"""
    m = re.search(r"\{.*\}", text or "", re.S)
    try: j = json.loads(m.group(0))
    except Exception: return None
    if not isinstance(j, dict) or "form_code" not in j: return None
    if vocab is not None and j["form_code"] not in vocab: return None
    return {"form_code": j["form_code"], "blank": j.get("blank"), "title_text": j.get("title_text")}
def blind_ids(rcr=RCR):
    """every page id that must never be trained on: blind EHRC 200 + EHBR 200 (identity keys), the blind classification sets (manifest blind_*), kn100, OCR/docs-api benches"""
    out = set()
    p = f"{rcr}/medgemma/r4/blind_keys_r5.json"
    if os.path.exists(p):
        k = json.load(open(p)); out |= set(k.get("ehrc_key2", [])) | set(k.get("ehbr_key", []))
    p = f"{rcr}/student/data/manifest.jsonl"
    if os.path.exists(p): out |= {d["key"] for d in J(p) if d.get("blind")}
    p = f"{rcr}/kn100/reference.json"
    if os.path.exists(p): out |= set(json.load(open(p)))
    for fn in ("ocr_bakeoff/sample.json", "bench/sample.json"):
        p = f"{rcr}/{fn}"
        if os.path.exists(p):
            def walk(o):
                if isinstance(o, str) and len(o) > 64 and o[64:65] == "_": out.add(o)
                elif isinstance(o, dict): [walk(v) for v in o.values()]; [walk(k) for k in o]
                elif isinstance(o, list): [walk(v) for v in o]
            walk(json.load(open(p)))
    return out
def excluded_files(extra_files=(), rcr=RCR):
    """file-level (sha) exclusion set: all pages of any file that holds a blind/kn100/bench page, plus ids/shas listed (one per line) in extra_files (e.g. the 200-page blind sample of a new hospital)"""
    ex = {sha(i) for i in blind_ids(rcr)}
    for f in extra_files:
        for l in open(f):
            l = l.strip()
            if l: ex.add(sha(l) if "_" in l and len(l) > 64 else l)
    return ex
