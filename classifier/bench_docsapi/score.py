"""Score classification + extraction; writes numbers-only summary json to WORK/summary.json and prints markdown tables.
python -m classifier.bench_docsapi.score"""
import json, collections, re, sys
from dateutil import parser as dp
from rapidfuzz import fuzz
from .common import *
from .extract import TYPES

def acc_table(pred, truth, l1s):
    per = collections.defaultdict(lambda: [0, 0])
    for i, t in truth.items():
        per[t][1] += 1; per[t][0] += pred.get(i) == t
    return per

def cls_scores(stage_cls, stage_text="ocr_gflash"):
    s = sample(); out = {}
    for name, st in (("docsapi_pickle", "cls_pickle_ocr_gflash"), ("go_llm_gemini", "cls_llm_ocr_gflash"), ("docsapi_pickle_docai", "cls_pickle_ocr_docai"), ("go_llm_gemini_docai", "cls_llm_ocr_docai")):
        r = load_stage(st)
        pred, raw = {}, {}
        for i in s:
            lab = r[i]["label"]; raw[i] = lab
            pred[i] = EVEN2L1.get(lab, "UNMAPPED:" + lab) if lab not in ("REJECTED_TOO_SHORT", "ERROR") else lab
        truth = {i: v["l1"] for i, v in s.items()}
        covered = {c for c in EVEN2L1.values()}
        per = acc_table(pred, truth, None); n = len(truth)
        ok = sum(pred[i] == truth[i] for i in truth)
        cov_ids = [i for i in truth if truth[i] in covered]
        key_ids = [i for i in truth if s[i]["truth_src"] == "blind_key"]
        conf = collections.Counter((truth[i], raw[i]) for i in truth if pred[i] != truth[i])
        out[name] = dict(overall=ok / n, n=n, per_class={c: dict(acc=a / b, n=b) for c, (a, b) in sorted(per.items())},
                         covered_acc=sum(pred[i] == truth[i] for i in cov_ids) / len(cov_ids), covered_n=len(cov_ids),
                         blind_key_acc=sum(pred[i] == truth[i] for i in key_ids) / len(key_ids), blind_key_n=len(key_ids),
                         rejected=sum(raw[i] == "REJECTED_TOO_SHORT" for i in truth), errors=sum(raw[i] == "ERROR" for i in truth),
                         top_confusions=[[a, b, c] for (a, b), c in conf.most_common(14)],
                         raw_dist=collections.Counter(raw.values()).most_common())
        ln = [r[i].get("latency_s", 0) for i in truth]; out[name]["latency_mean_s"] = sum(ln) / len(ln)
        if name.startswith("go_"):
            ti = sum(r[i].get("in_tok", 0) for i in truth); to = sum(r[i].get("out_tok", 0) for i in truth)
            out[name]["cost_per_page_usd"] = cost("gflash", ti, to) / len(truth)
    return out

# ---------- extraction ----------
def norm_date(x):
    if not x or not isinstance(x, str): return None
    try: return dp.parse(x, dayfirst=True).strftime("%Y-%m-%d")
    except Exception: return None
def alnum(x): return re.sub(r"[^A-Z0-9]", "", str(x).upper()) if x else ""
def name_ok(a, b):
    a, b = (a or "").strip().lower(), (b or "").strip().lower()
    if not a and not b: return True
    return bool(a and b and fuzz.token_set_ratio(a, b) >= 80)
def lst(x): return [str(v if not isinstance(v, dict) else v.get("name", "")) for v in (x or []) if v]
def f1(pred, ref, thr=85):
    pred, ref = [p.lower() for p in pred], [r.lower() for r in ref]
    if not ref and not pred: return None
    if not ref or not pred: return 0.0
    used, tp = set(), 0
    for p in pred:
        best = max(((fuzz.token_set_ratio(p, r), k) for k, r in enumerate(ref) if k not in used), default=(0, -1))
        if best[0] >= thr: used.add(best[1]); tp += 1
    pr, rc = tp / len(pred), tp / len(ref); return 0 if tp == 0 else 2 * pr * rc / (pr + rc)
def val_norm(v): 
    m = re.search(r"-?\d+(?:\.\d+)?", str(v or "")); return m.group(0) if m else str(v or "").strip().lower()
def lab_pairs(tests):
    return [f"{(t.get('name') or '')}={val_norm(t.get('value'))}" for t in (tests or []) if isinstance(t, dict) and t.get("name")]
def pair_f1(pred, ref):
    # name must fuzzy-match AND value equal
    if not ref and not pred: return None
    if not ref or not pred: return 0.0
    used, tp = set(), 0
    for p in pred:
        pn, pv = p.rsplit("=", 1)
        for k, r in enumerate(ref):
            rn, rv = r.rsplit("=", 1)
            if k not in used and rv == pv and fuzz.token_set_ratio(pn.lower(), rn.lower()) >= 85: used.add(k); tp += 1; break
    pr, rc = tp / len(pred), tp / len(ref); return 0 if tp == 0 else 2 * pr * rc / (pr + rc)

def mean(xs): xs = [x for x in xs if x is not None]; return (sum(xs) / len(xs), len(xs)) if xs else (None, 0)

def ext_scores():
    s = sample(); ref = load_stage("ext_ref"); res = {}
    for ex in ("even_py", "even_py_docai", "even_go", "gem", "sonnet"):
        r = load_stage(f"ext_{ex}")
        for t in TYPES:
            ids = [i for i in ref if s[i]["l1"] == t and ref[i].get("out") and i in r and r[i] and r[i].get("out") is not None]
            if not ids: continue
            m = collections.defaultdict(list); P = lambda i: r[i]["out"]; R = lambda i: ref[i]["out"]
            for i in ids:
                p, g = P(i), R(i)
                if "patient_name" in p: m["patient_name"].append(float(name_ok(p.get("patient_name"), g.get("patient_name"))))
                if "uhid" in p and alnum(g.get("uhid")): m["uhid"].append(float(alnum(p.get("uhid")) == alnum(g.get("uhid"))))
                for dk in ("report_date", "admission_date", "discharge_date", "prescription_date"):
                    if dk in g and norm_date(g.get(dk)) and dk in p: m[dk].append(float(norm_date(p.get(dk)) == norm_date(g.get(dk))))
                if t == "PRESCRIPTION" and "doctor_name" in p: m["doctor_name"].append(float(name_ok(p.get("doctor_name"), g.get("doctor_name"))))
                if t == "LAB_REPORT":
                    m["test_names_f1"].append(f1(lst(p.get("tests")), lst(g.get("tests")))); m["test_name+value_f1"].append(pair_f1(lab_pairs(p.get("tests")), lab_pairs(g.get("tests"))))
                if t == "DISCHARGE_SUMMARY":
                    m["diagnoses_f1"].append(f1(lst(p.get("diagnoses")), lst(g.get("diagnoses")))); m["medicines_f1"].append(f1(lst(p.get("medicines")), lst(g.get("medicines"))) if "medicines" in p else None)
                if t == "PRESCRIPTION":
                    m["tests_advised_f1"].append(f1(lst(p.get("tests_advised")), lst(g.get("tests_advised")))); 
                    if "medicines" in p: m["medicines_f1"].append(f1(lst(p.get("medicines")), lst(g.get("medicines"))))
            res.setdefault(ex, {})[t] = {k: dict(score=mean(v)[0], n=mean(v)[1]) for k, v in m.items()}
            res[ex][t]["_docs"] = len(ids)
            res[ex][t]["_cost_per_doc_usd"] = sum(cost({"even_py": "gflash", "even_py_docai": "gflash", "even_go": "gflash", "gem": "gflash", "sonnet": "sonnet"}[ex], r[i].get("in_tok") or 0, r[i].get("out_tok") or 0) for i in ids) / len(ids)
            res[ex][t]["_latency_mean_s"] = sum(r[i].get("latency_s") or 0 for i in ids) / len(ids)
    rr = [ref[i] for i in ref if ref[i].get("out")]
    res["_ref"] = dict(docs=len(rr), cost_per_doc_usd=sum(cost("opus", x.get("in_tok") or 0, x.get("out_tok") or 0) for x in rr) / max(1, len(rr)), latency_mean_s=sum(x.get("latency_s") or 0 for x in rr) / max(1, len(rr)), failed=sum(1 for x in ref.values() if not x.get("out")))
    return res

def ocr_cost(stage="ocr_gflash"):
    r = load_stage(stage); n = len(r)
    return dict(pages=n, cost_per_page_usd=(DOCAI_PER_PAGE if stage == "ocr_docai" else sum(cost("gflash", x["in_tok"], x["out_tok"]) for x in r.values()) / n), latency_mean_s=sum(x["latency_s"] for x in r.values()) / n,
                empty=sum(1 for x in r.values() if not x["text"].strip()))

if __name__ == "__main__":
    out = dict(classification=cls_scores(None), extraction=ext_scores(), ocr_substitute=ocr_cost(), ocr_docai=ocr_cost("ocr_docai"))
    json.dump(out, open(f"{WORK}/summary.json", "w"), indent=1); print(json.dumps(out, indent=1)[:6000])
