"""Build the Opus boundary answer key for 40 MULTIPLE files (images) and 40 EHRC files (labels only).
Usage: segment_key.py multiple OUT.jsonl [--n 40] [--limit K]   (Bedrock Opus 5.5, ap-south-1)
       segment_key.py ehrc OUT.jsonl [--n 40]                    (key = label sequence, no model call)"""
import json, os, sys, random, time, argparse, collections, io
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
SYSTEM = """You are a medical-records page segmenter. You are shown the pages of ONE scanned file from an Indian hospital's records, in order, each introduced by a line 'Page N:'. The file may contain several separate documents stapled or scanned together (for example a lab report followed by a prescription followed by an invoice), or just one multi-page document.

Task: say where each separate document starts and ends.

Rules:
- A new document starts where the kind of document changes (lab report -> prescription), or where a fresh document of the same kind begins (a second consent form, a second invoice, a different patient visit's prescription, a new report with its own header/title/date and signature block).
- Continuation pages belong to the open document: pages with no title of their own that carry on the table, text, report or form of the previous page, the second side of a form, a back page, attachments of the same report, further images of the same radiology study.
- Blank or near-blank pages (scan artefacts, blank backs) never start a document; attach them to the document before them (or the first document if they come first).
- Every page must be in exactly one document; ranges are contiguous, ordered and cover all pages without gaps or overlaps.
- Do not over-split: a long single report with a repeated running header is one document. Do not under-split: clearly different documents are separate even when the type is similar.
- Judge from the page content only; do not guess from file position.

Output ONLY a JSON object, no other words:
{"documents": [{"start_page": <int>, "end_page": <int>, "type": "<short generic type, e.g. lab report, prescription, invoice, consent form, discharge summary, radiology report, radiology image, clinical notes, id card, other>"}]}
Never include patient names, numbers or any text copied from the pages. Page numbers are the numbers in the 'Page N:' lines.

Reminder of the output format, because it must be machine-parsed: a single JSON object with the key "documents", whose value is a list of objects with integer start_page, integer end_page and a short type string. Pages are numbered as given; the ranges must tile the whole page list exactly once. If the whole file is one document, return a single object spanning every page. If a page is unreadable, attach it to its neighbour rather than making it a separate document unless it is clearly a different document. Think about where the content, layout, issuing department, date and header change before deciding; prefer boundaries supported by a visible change of header, title, letterhead or document type."""

def shrink(path, max_side=1400):
    from PIL import Image
    im = Image.open(path).convert("RGB"); im.thumbnail((max_side, max_side))
    b = io.BytesIO(); im.save(b, "JPEG", quality=80); return b.getvalue()

def multiple(a):
    import boto3
    try: from classifier.aws_federation import session as _bsess
    except ImportError: from aws_federation import session as _bsess
    rows = [json.loads(l) for l in open(f"{DATA}/multiple_labels.jsonl")]
    docs = collections.defaultdict(list)
    for r in rows: docs[r["doc"]].append(r)
    ids = sorted(d for d, v in docs.items() if len(v) >= 2)
    random.Random(7).shuffle(ids); ids = ids[:a.n]
    if a.limit: ids = ids[:a.limit]
    rt = _bsess(profile_name="bedrock").client("bedrock-runtime", region_name="ap-south-1")
    system = [{"text": SYSTEM}, {"cachePoint": {"type": "default"}}]
    done = {json.loads(l)["doc"] for l in open(a.out)} if os.path.exists(a.out) else set()
    for d in ids:
        if d in done: continue
        pg = sorted(docs[d], key=lambda r: r["page"]); content = []
        for r in pg:
            content += [{"text": f"Page {r['page']}:"}, {"image": {"format": "jpeg", "source": {"bytes": shrink(f"{DATA}/multiple_pages/{d}__p{r['page']}.jpg")}}}]
        content.append({"text": "Give the JSON for this file."})
        for k in range(4):
            try:
                r = rt.converse(modelId="global.anthropic.claude-opus-5-5", system=system,
                    messages=[{"role": "user", "content": content}], inferenceConfig={"maxTokens": 1500})
                x = next(b["text"] for b in r["output"]["message"]["content"] if "text" in b)
                docsout = json.loads(x[x.find("{"): x.rfind("}") + 1])["documents"]; u = r["usage"]
                rec = {"doc": d, "n_pages": len(pg), "documents": docsout, "cache_read": u.get("cacheReadInputTokens", 0),
                       "cache_write": u.get("cacheWriteInputTokens", 0), "input": u["inputTokens"], "output": u["outputTokens"]}
                break
            except Exception as e:
                rec = {"doc": d, "error": str(e)[:150]}; time.sleep(4 * (k + 1))
        with open(a.out, "a") as f: f.write(json.dumps(rec) + "\n")
        print(d[:8], {k: v for k, v in rec.items() if k in ("n_pages", "cache_read", "cache_write", "input", "error")}, flush=True)

def ehrc(a):
    f = [json.loads(l) for l in open(f"{DATA}/final_labels.jsonl")]
    g = collections.defaultdict(list)
    for r in f: g[r["sha256"]].append(r)
    ids = sorted(s for s, v in g.items() if len({r["form_code"] for r in v}) >= 3)
    random.Random(7).shuffle(ids)
    with open(a.out, "w") as o:
        for s in ids[:a.n]:
            pg = sorted(g[s], key=lambda r: r["page"]); docs = []; lead = []
            for r in pg:   # labels-only key: a run of one form code is a document, blanks attach
                if r.get("blank") and docs: docs[-1]["end_page"] = r["page"]
                elif r.get("blank"): lead.append(r["page"])
                elif docs and docs[-1]["type"] == r["form_code"]: docs[-1]["end_page"] = r["page"]
                else:
                    docs.append({"start_page": lead[0] if lead and not docs else r["page"], "end_page": r["page"], "type": r["form_code"]})
            if not docs and lead: docs.append({"start_page": lead[0], "end_page": lead[-1], "type": None})
            o.write(json.dumps({"sha256": s, "n_pages": len(pg), "documents": docs}) + "\n")

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("mode"); ap.add_argument("out"); ap.add_argument("--n", type=int, default=40); ap.add_argument("--limit", type=int)
    a = ap.parse_args(); {"multiple": multiple, "ehrc": ehrc}[a.mode](a)
