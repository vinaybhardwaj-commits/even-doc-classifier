"""Even's two classification paths on page text.
 A. Docs API /classify_doc: doc_classification_pipeline.pkl (TF-IDF + logistic regression, 9 classes). Loads ONLY on Python 3.11 with dill 0.3.7, scikit-learn 1.4.1.post1
    (its pre_process_text function is dill-pickled bytecode from a 3.11 interpreter; Python 3.10 fails with 'SystemError: unknown opcode'). Endpoint rule: < 20 words -> HTTP 400.
 B. Go ocrclient.ClassifyDoc LLM path (flag LLM_FOR_CLASSIFY_DOCUMENT): 10-way prompt + JSON schema on openai.DefaultMiniModel. Substituted by Gemini 3.5 Flash (Vertex).
 The Go prompt is read from the read-only source tree at run time (not copied).
python -m classifier.bench_docsapi.classify [text_stage]"""
import sys, re, json, dill
from concurrent.futures import ThreadPoolExecutor
from .common import *
PKL = f"{SRC}/ml/docs_processing/api/doc_classification_pipeline.pkl"
LABEL_MAP = {0:"BIRTH_CERTIFICATE",1:"IMMUN_CERTIFICATE",2:"LAB_REPORT",3:"PRESCRIPTION",4:"INVOICE",5:"DISCHARGE_SUMMARY",6:"RADIOLOGY_REPORT",7:"INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES",8:"DIAGNOSTIC_REPORT"}  # constants.DOC_LABEL_MAP

def go_prompt():
    s = open(f"{SRC}/integrations/client/ocrclient/doc_classifier.go").read()
    body = s.split("const docClassificationPrompt = ", 1)[1].split("\n\nconst", 1)[0]
    return "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', body))

def pickle_classify(pipe, text):
    if len(text.strip().split()) < 20: return dict(label="REJECTED_TOO_SHORT", latency_s=0)
    t0 = time.time(); y = pipe.predict([text])[0]; return dict(label=LABEL_MAP[int(y)], latency_s=time.time()-t0)

def llm_classify(text, prompt):
    schema = {"type": "OBJECT", "properties": {"doc_type": {"type": "STRING"}}, "required": ["doc_type"]}
    r = llm("gflash", prompt, user_text=text or "(empty)", max_tokens=200, json_schema=schema)
    j = parse_json(r["text"]) or {}
    return dict(label=str(j.get("doc_type", "ERROR")).strip().upper(), in_tok=r["in_tok"], out_tok=r["out_tok"], latency_s=r["latency_s"], error=r.get("error"))

if __name__ == "__main__":
    stage = sys.argv[1] if len(sys.argv) > 1 else "ocr_gflash"
    texts = load_stage(stage); pipe = dill.load(open(PKL, "rb")); prompt = go_prompt(); ids = list(sample())
    for i in ids: cached(f"cls_pickle_{stage}", i, lambda: pickle_classify(pipe, texts[i]["text"]))
    with ThreadPoolExecutor(10) as ex: list(ex.map(lambda i: cached(f"cls_llm_{stage}", i, lambda: llm_classify(texts[i]["text"], prompt)), ids))
    print("done", len(ids))
