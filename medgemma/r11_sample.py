"""R11 Step A sample: 150 handwritten EHBR pages (Opus reads, distinct files, not excluded) + 50 Kannada pages (EHRC Opus reads; EHBR has only 6).
Pages rendered from the mirrored PDFs at native embedded-image resolution. Output (PHI, off-repo): ~/rcr/r11/{sample.json,img/}"""
import json, re, random, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fitz
from cycle import exclusion as X
H = os.path.expanduser("~/rcr"); O = f"{H}/r11"; random.seed(11)
ex = X.load(); HW = {"HANDWRITTEN_NOTE_UNTITLED","PROGRESS_NOTE","OPERATIVE_NOTE_HANDWRITTEN","REGULAR_DRUG_PRESCRIPTIONS","ER_ASSESSMENT_AND_OBSERVATION","NURSES_PROGRESS_NOTES","CROSS_CONSULT_REPLY","OPD_RECORD"}
KN = re.compile("[ಀ-೿]"); idx = json.load(open(f"{H}/teach/obj_index.json"))
def rows(f): return [json.loads(l) for l in open(f)]
def pick(rs, n, pred, perfile=1):
    c = [r for r in rs if not ex.hit(r["page_id"]) and pred(r) and r["page_id"].rsplit("_",1)[0] in idx]
    random.shuffle(c); seen = {}; out = []
    for r in c:
        s = r["page_id"].rsplit("_",1)[0]
        if seen.get(s, 0) < perfile: seen[s] = seen.get(s, 0) + 1; out.append(r)
        if len(out) == n: break
    return out
hw = pick(rows(f"{H}/teach/out_bedrock_opus_ehbr_01.jsonl"), 150, lambda r: r["form_code"] in HW and 300 < len(r["transcription"]) < 3500 and len(KN.findall(r["transcription"])) < 5)
kn = pick(rows(f"{H}/teach/out_bedrock_opus_ehrc_01.jsonl"), 50, lambda r: len(KN.findall(r["transcription"])) > 100 and len(r["transcription"]) < 3500)
def render(pid):
    sha, pg = pid.rsplit("_", 1); pdf = f"{O}/pdf/{sha}.pdf"
    if not os.path.exists(pdf): subprocess.run(["/home/eta/google-cloud-sdk/bin/gcloud", "storage", "cp", f"gs://clinical-infra-mrd-drive-mirror/{idx[sha]}", pdf], check=True)
    d = fitz.open(pdf); p = d[int(pg)]  # ids are 0-based (verified visually)
    imgs = p.get_images(); w = max((i[2] for i in imgs), default=0)
    z = min(4.0, max(1.0, (w / p.rect.width) if w else 200/72)) 
    p.get_pixmap(matrix=fitz.Matrix(z, z)).save(f"{O}/img/{pid}.png")
from concurrent.futures import ThreadPoolExecutor
def dl(r):
    sha = r["page_id"].rsplit("_", 1)[0]; pdf = f"{O}/pdf/{sha}.pdf"
    if not os.path.exists(pdf): subprocess.run(["/home/eta/google-cloud-sdk/bin/gcloud", "storage", "cp", "-q", f"gs://clinical-infra-mrd-drive-mirror/{idx[sha]}", pdf], capture_output=True)
with ThreadPoolExecutor(12) as ex_: list(ex_.map(dl, hw + kn))
S = {"hw": [], "kn": []}
for k, rs in (("hw", hw), ("kn", kn)):
    for r in rs:
        try: render(r["page_id"]); S[k].append(dict(id=r["page_id"], form=r["form_code"], ref=r["transcription"], drugs=(r.get("fields") or {}).get("medicines")))
        except Exception as e: print("skip", r["page_id"][:8], e)
json.dump(S, open(f"{O}/sample.json", "w"), ensure_ascii=False); print({k: len(v) for k, v in S.items()})
