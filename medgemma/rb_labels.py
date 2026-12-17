"""Phase 1.3 / Phase 2 inventory: usable read-labels on disk per reader-B/C page type.
Page type = latest staging manifest form_code (ehrc run-20261217c, ehbr run-20261216b-ehbr) where the page falls in a doc range, else the pipeline form label (run-ehrc-v6 / final_labels_v5 / ehbr titles).
A read is usable when: engine Opus (any), OR >= 2 independent reads (different engine or different teacher file) agree (normalised CER <= 2%). A single Sonnet/other read alone is never used.
Exclusion: cycle.exclusion (pages + files) -- hard.
  python medgemma/rb_labels.py [count|build]   count -> ~/rcr/readerB/inventory.json ; build -> ~/rcr/readerB/labels.jsonl (page id, type, form, text, source, agree)"""
import os, sys, json, glob, re, csv, collections, statistics as st
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rapidfuzz.distance import Levenshtein
R = os.path.expanduser("~/rcr"); O = f"{R}/readerB"
sha = lambda i: i.rsplit("_", 1)[0]
pid = lambda s, p0: f"{s}_{int(p0):04d}"
def J(p):
    for l in open(p, errors="ignore"):
        l = l.strip()
        if l.startswith("{"):
            try: yield json.loads(l)
            except Exception: pass
SRC = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "classifier/ocr/sample.py")).read()
CODES = lambda k: set(re.search(rf'"{k}": \(\d+, "(.*?)"', SRC).group(1).split())
PRINTED = CODES("printed_filled"); OUTSIDE = CODES("outside_reports"); HW = CODES("handwritten")
TABLES = CODES("tables") | {"BLOOD_SUGAR_MONITORING_CHART", "INTAKE_OUTPUT_CHART", "PHLEBITIS_MONITORING_CHART", "BLOOD_TRANSFUSION_MONITORING", "DIALYSIS_FLOW_SHEET", "INVESTIGATION_LOG", "OT_TRACKING_SHEET", "SSI_TRACKING_SHEET", "CHEMOTHERAPY_ADMINISTRATION_RECORD", "SPONGE_COUNT_RECORD", "EQUIPMENT_USAGE_LOG", "ANAESTHESIA_INTRAOP_RECORD", "INTRAOP_NURSING_RECORD"}
PRINTED |= {"CONSENT_HIV_TESTING", "CONSENT_BLOOD_TRANSFUSION", "CONSENT_ICU_ADMISSION", "CONSENT_AUDIO_VIDEO_RECORDING", "PATIENT_RIGHTS_RESPONSIBILITIES", "INFO_ADMISSION_DISCHARGE", "ORIENTATION_CHECKLIST", "ROOM_READINESS_CHECKLIST", "FALL_PREVENTION_EDUCATION", "PREOPERATIVE_INSTRUCTIONS", "PRE_SURGERY_CHECKLIST", "RISK_ASSESSMENT_CAPS"}
OUTSIDE |= {"LAB_CLINICAL_PATHOLOGY", "LAB_HISTOPATHOLOGY", "LAB_MICROBIOLOGY", "ECG_TRACING"} - {"ECG_TRACING"}
def ptype(code):
    return "handwritten" if code in HW else "tables" if code in TABLES else "outside_reports" if code in OUTSIDE else "printed_filled" if code in PRINTED else None
def norm(t): return re.sub(r"\s+", " ", re.sub(r"[^\w|]+", " ", t.lower())).strip()
def cer(a, b):
    a, b = norm(a), norm(b); return Levenshtein.distance(a, b) / max(1, len(b))
def eng_rank(e):
    e = (e or "").lower(); return 3 if "opus" in e else (2 if "bedrock" in e else 1)
def v_rule(code, doc_code):
    """V ruling 17 Dec 22:30: handwritten backs of progress charts are PROGRESS_NOTE, not HANDWRITTEN_NOTE_UNTITLED (page type is unchanged: both are 'handwritten')."""
    return "PROGRESS_NOTE" if code == "HANDWRITTEN_NOTE_UNTITLED" and doc_code == "PROGRESS_NOTE" else code
def labels_forms():
    form = {}
    for r in J(f"{R}/run-ehrc-v6/resolve/pages.jsonl"): form[pid(r["sha256"], int(r["page"]) - 1)] = r["form_code"]
    for r in J(f"{R}/xl/final_labels_v5.jsonl"): form.setdefault(pid(r["sha256"], int(r["page"]) - 1), r["form_code"])
    for f in glob.glob(f"{R}/ehbr/*/titles.jsonl"):
        for r in J(f):
            if r.get("form_code"): form.setdefault(r["id"], r["form_code"])
    return form
def manifest_forms(form):
    """doc-level manifest labels. Convention verified: page ids are 0-based (manifest first_page-1 .. last_page-1; 66% page/doc form agreement vs 31% with 1-based). A page is kept when its page-level form and the manifest doc form give the same page TYPE; a different type drops the page."""
    n = 0; doc = {}
    for h in ("ehrc", "ehbr"):
        for r in J(f"{O}/man/{h}.jsonl"):
            if not r.get("form_code") or not r.get("sha256"): continue
            for p in range(int(r["first_page"]) - 1, int(r["last_page"])):
                i = pid(r["sha256"], p)
                if form.get(i) != r["form_code"]: n += 1
                doc[i] = r["form_code"]
    return doc, n
def collect(form):
    reads = collections.defaultdict(list); sha16 = {}
    for i in form: sha16.setdefault(sha(i)[:16], sha(i))
    unmapped = collections.Counter()
    def add(i, tx, eng, src, cost=None):
        if not isinstance(tx, str) or len(tx.strip()) < 40: return
        if re.fullmatch(r"[0-9a-f]{64}_\d{4}", i): pass
        elif re.fullmatch(r"[0-9a-f]{16}_\d+", i) and i[:16] in sha16: i = pid(sha16[i[:16]], int(i.split("_")[1]))
        elif re.fullmatch(r"[0-9a-f]{16}_p\d+", i) and i[:16] in sha16: i = pid(sha16[i[:16]], int(i.split("_p")[1]) - 1)
        else: unmapped[src] += 1; return
        reads[i].append((eng, tx.strip(), src))
    for r in J(f"{R}/rx/rx.jsonl"):
        if r.get("kind") == "read": add(r["id"], r.get("text"), r.get("engine"), "rx")
    for f in sorted(glob.glob(f"{R}/teach/out_*.jsonl")):
        b = os.path.basename(f)
        for r in J(f):
            if re.search(r"_s\d$", r.get("page_id", "")): continue
            add(r.get("page_id", ""), r.get("transcription"), r.get("engine"), b)
    return reads, unmapped
def build(write=False):
    import cycle.exclusion as XL
    X = XL.load(R); form = labels_forms(); n_form = len(form); docf, nchg = manifest_forms(form)
    reads, unm = collect(form); inv = collections.defaultdict(collections.Counter); out = []
    for i, rs in reads.items():
        code = form.get(i) or docf.get(i); code = v_rule(code, docf.get(i)); t = ptype(code) if code else None
        if not t: inv["untyped"]["pages"] += 1; continue
        if i in docf and ptype(docf[i]) != t: inv[t]["label_conflict_page_vs_manifest"] += 1; continue   # same page type under both labels is fine; a different type drops the page
        if sha(i) in X.files or X.hit(i): inv[t]["excluded_by_guard"] += 1; continue
        inv[t]["pages_with_read"] += 1
        opus = [r for r in rs if eng_rank(r[0]) == 3]
        best = None; why = None
        if opus: best, why = opus[0], "opus"
        elif len(rs) >= 2:
            for a in range(len(rs)):
                for b in range(a + 1, len(rs)):
                    if (rs[a][0], rs[a][2]) == (rs[b][0], rs[b][2]): continue
                    if cer(rs[a][1], rs[b][1]) <= 0.02: best, why = max((rs[a], rs[b]), key=lambda r: eng_rank(r[0])), "agree2"; break
                if best: break
        if best: inv[t][why] += 1; out.append(dict(id=i, type=t, form=code, text=best[1], engine=best[0], why=why, src=best[2]))
        else: inv[t]["rejected_single_or_disagree"] += 1
    summ = {k: dict(v) for k, v in inv.items()}; summ["_meta"] = dict(forms=n_form, page_vs_manifest_conflicts=nchg, unmapped_reads_by_src=dict(unm.most_common(8)), usable=len(out), guard_files=len(X.files))
    json.dump(summ, open(f"{O}/inventory.json", "w"), indent=1); print(json.dumps(summ, indent=1))
    if write:
        with open(f"{O}/labels.jsonl", "w") as f:
            for r in out: f.write(json.dumps(r, ensure_ascii=False) + "\n")
if __name__ == "__main__": build(write=len(sys.argv) > 1 and sys.argv[1] == "build")
