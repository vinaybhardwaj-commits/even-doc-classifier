"""Field extraction: Even's extractors vs direct vision extraction vs an Opus-on-image reference.
Docs = sample pages whose truth L1 is LAB_REPORT, DISCHARGE_SUMMARY or PRESCRIPTION (each page treated as one document).
Extractors (names used in results):
  ref_opus        Opus 5.5 on the page image, unified schema   (REFERENCE, not scored against itself)
  even_py_text    Even Python path on page text: lab = openai_functions.path_lab_value_extraction (prompt + remove_hallucinated_params); discharge/prescription =
                  ocrclient DefaultSystemPrompt + the Go ExtractedSummary field list as /extract_metadata schema. LLM gpt-4o-mini -> Gemini 3.5 Flash. Text = Gemini OCR substitute.
  even_go_vision  prescriptions only: docclassify prescriptionContentsPrompt (read from Go source) on the image, gemini-3.5-flash as in Go. No UHID / medicine fields exist in it.
  gem_direct      Gemini 3.5 Flash on the image, unified schema
  sonnet_direct   Sonnet 5.5 on the image, unified schema
python -m classifier.bench_docsapi.extract [ref|even_py|even_go|gem|sonnet ...]"""
import sys, re, json, types as _t, importlib.util
from concurrent.futures import ThreadPoolExecutor
from .common import *

TYPES = ("LAB_REPORT", "DISCHARGE_SUMMARY", "PRESCRIPTION")
SCHEMAS = {
 "LAB_REPORT": '{"patient_name": str|null, "uhid": str|null, "report_date": "YYYY-MM-DD"|null, "tests": [{"name": str, "value": str}]}',
 "DISCHARGE_SUMMARY": '{"patient_name": str|null, "uhid": str|null, "admission_date": "YYYY-MM-DD"|null, "discharge_date": "YYYY-MM-DD"|null, "diagnoses": [str], "medicines": [str]}',
 "PRESCRIPTION": '{"patient_name": str|null, "uhid": str|null, "doctor_name": str|null, "prescription_date": "YYYY-MM-DD"|null, "tests_advised": [str], "medicines": [str]}',
}
DIRECT = ("You read one scanned page of an Indian hospital record (printed or handwritten) and extract fields. The page is a {t}. Reply with ONLY a JSON object of this shape: {s}. "
          "Rules: read only what is on the page; null or [] when absent; never invent. patient_name is the patient, never the doctor. uhid is the patient's UHID/MR number exactly as written. "
          "Dates dd/mm/yyyy unless printed otherwise; output YYYY-MM-DD only when day, month and year are all legible, else null. tests: every analyte row with its result value as written (lab); "
          "medicines are drug names only, without dose; diagnoses are the diagnosis terms; tests_advised are the investigations advised.")
GO_DEFAULT = "Carefully analyse the provided text, extracted from a %s document and extract out the fields present in the `extract` function. Ensure high accuracy due to sensitive nature of data."
# ocrclient: DefaultSystemPrompt(docType), ExtractedSummary json tags from extract_discharge_summary.go (the docclassifypb schemas are not in the copied tree)
DISCHARGE_FIELDS = {"admission_date": "string", "discharge_date": "string", "diet_advice": "string", "discharge_advice": "string", "diagnoses": "list of strings", "procedure_types": "list of strings",
  "previous_medical_history_symptoms": "list of strings", "previous_medical_history_conditions": "list of strings", "tests_prescribed_post_discharge": "list of strings", "medicines": "list of strings",
  "planned_procedure": "boolean", "followup_date": "string"}
PRESC_FIELDS = {"doctor_name": "string", "patient_name": "string", "prescription_date": "string", "tests": "list of strings", "medicines": "list of strings", "diagnosis": "list of strings", "symptoms": "list of strings"}

def even_openai_functions():
    sys.modules.setdefault("models", _t.SimpleNamespace(DOC_TYPES=str))
    sp = importlib.util.spec_from_file_location("even_openai_functions", f"{SRC}/ml/docs_processing/api/openai_functions.py"); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m

def go_prescription_prompt():
    s = open(f"{SRC}/integrations/docclassify/read_prescription_contents.go").read()
    return s.split("const prescriptionContentsPrompt = `", 1)[1].split("`", 1)[0]

def remove_hallucinated_params(page_text, params):   # processors.py:135 (3-line equivalent)
    t = page_text.lower(); return [p for p in params if any(w in t for w in str(p.get("param_name", "")).lower().split())]

def run_ref(pid, t, model="opus"):
    r = llm(model, DIRECT.format(t=t.replace("_", " ").lower(), s=SCHEMAS[t]), jpeg=page_jpeg(pid), max_tokens=8000)
    return dict(out=parse_json(r["text"]), **{k: r.get(k) for k in ("in_tok", "out_tok", "latency_s", "error")})

def run_gem(pid, t): 
    r = llm("gflash", DIRECT.format(t=t.replace("_", " ").lower(), s=SCHEMAS[t]), jpeg=page_jpeg(pid), max_tokens=8000)
    return dict(out=parse_json(r["text"]), **{k: r.get(k) for k in ("in_tok", "out_tok", "latency_s", "error")})

def run_even_go(pid, t):
    if t != "PRESCRIPTION": return None
    sysmsg = go_prescription_prompt() + '\nReply with ONLY a JSON object: {"doctor_name": str, "patient_name": str, "date_as_written": str, "date_read": "CLEAR|PARTIAL|UNREADABLE|ABSENT", "prescription_date": str, "tests_advised": [str], "confidence": number}.'
    r = llm("gflash", sysmsg, user_text="Read this file and fill every field.\n\nBooked items:", jpeg=page_jpeg(pid), max_tokens=6000)
    j = parse_json(r["text"]) or {}
    if j.get("date_read") != "CLEAR": j["prescription_date"] = None   # normalizeContents(): keep date only when CLEAR
    return dict(out=j, **{k: r.get(k) for k in ("in_tok", "out_tok", "latency_s", "error")})

def run_even_py(pid, t, text):
    if t == "LAB_REPORT":
        fd, _, msgs = even_openai_functions().path_lab_value_extraction(text, True)
        props = fd["function"]["parameters"]["properties"]
        sysmsg = msgs[0]["content"] + " Reply with ONLY a JSON object with these properties: " + json.dumps(props)
        r = llm("gflash", sysmsg, user_text=text, max_tokens=8000); j = parse_json(r["text"]) or {}
        params = remove_hallucinated_params(text, [p for p in j.get("parameters", []) if isinstance(p, dict)])
        out = dict(patient_name=j.get("patient_name"), report_date=j.get("report_date"), tests=[dict(name=p.get("param_name"), value=p.get("value")) for p in params])
    else:
        fields = DISCHARGE_FIELDS if t == "DISCHARGE_SUMMARY" else PRESC_FIELDS
        sysmsg = GO_DEFAULT % t + " Reply with ONLY a JSON object with these fields: " + json.dumps(fields)
        r = llm("gflash", sysmsg, user_text=text, max_tokens=8000); j = parse_json(r["text"]) or {}
        out = dict(j)
        if t == "PRESCRIPTION": out["tests_advised"] = j.get("tests")
    return dict(out=out, **{k: r.get(k) for k in ("in_tok", "out_tok", "latency_s", "error")})

if __name__ == "__main__":
    which = sys.argv[1:] or ["ref", "even_py", "even_go", "gem", "sonnet"]
    s = sample(); docs = {i: v["l1"] for i, v in s.items() if v["l1"] in TYPES}
    OCR = os.environ.get("OCR_STAGE", "ocr_gflash"); texts = load_stage(OCR); SUF = "" if OCR == "ocr_gflash" else "_docai"
    fns = dict(ref=lambda i, t: run_ref(i, t, "opus"), sonnet=lambda i, t: run_ref(i, t, "sonnet"), gem=run_gem, even_go=run_even_go,
               even_py=lambda i, t: run_even_py(i, t, texts[i]["text"]))
    for w in which:
        with ThreadPoolExecutor(6) as ex: list(ex.map(lambda it: cached(f"ext_{w}" + (SUF if w == "even_py" else ""), it[0], lambda: fns[w](*it)), docs.items()))
        print(w, "done", len(docs))
