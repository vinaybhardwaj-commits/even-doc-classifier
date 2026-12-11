"""OCR text per page.
EVEN_PROD row (Docs API /ocr extract_text on an image = Google Document AI OCR, location us, then rearrange_doc_ai_text): needs DOCAI_PROCESSOR_ID.
None exists in clinical-infra/us (list_processors empty) and creating one was not authorised, so it was NOT run. The substitute below is Gemini 3.5 Flash
transcription, used only as the text input for Even's text-based classifier/extractors (so those numbers are 'Even's models on good OCR text').
python -m classifier.bench_docsapi.ocr_text [gflash|docai]"""
import sys, os, json
from concurrent.futures import ThreadPoolExecutor
from .common import *
PROMPT = ("You are a document OCR engine for scanned hospital records (English, Kannada, Hindi; printed and handwritten). Transcribe ALL text on the page exactly as written, "
 "in natural reading order, top to bottom. Keep Kannada/Hindi in their own script. Tables: one line per row, cells separated by ' | '. Mark checkboxes [x] or [ ]. "
 "Handwriting: transcribe as best you can; [illegible] for unreadable words. Include stamps, headers, footers and printed labels. Do not summarise, correct or comment. Output only the transcription.")

def gflash(pid):
    r = llm("gflash", PROMPT, jpeg=page_jpeg(pid), max_tokens=12000); return r

def docai(pid):
    """Even's own path: ocr.py doc_ai_text_extraction -> rearrange_doc_ai_text (imported from the read-only source tree at run time, not copied)."""
    import sys as _s; _s.path.insert(0, f"{SRC}/ml/docs_processing/api")
    os.environ.setdefault("PROJECT_ID", "clinical-infra")
    import ocr as even_ocr   # needs PROCESSOR_ID env
    t0 = time.time()
    for k in range(8):
        try: _, lines = even_ocr.doc_ai_text_extraction(page_png(pid), "image/png"); break
        except Exception as e:
            if "ResourceExhausted" not in type(e).__name__ or k == 7: raise
            time.sleep(10 + 8 * k)
    return dict(text="\n".join(lines), in_tok=0, out_tok=0, latency_s=time.time()-t0)

if __name__ == "__main__":
    eng = sys.argv[1] if len(sys.argv) > 1 else "gflash"; fn = dict(gflash=gflash, docai=docai)[eng]
    ids = list(sample()); stage = f"ocr_{eng}"
    def one(i): return cached(stage, i, lambda: fn(i))
    with ThreadPoolExecutor(3 if eng == 'docai' else 10) as ex: res = list(ex.map(one, ids))
    print(eng, len(res), "errors", sum(1 for r in res if r.get("error") or not r["text"].strip()))
