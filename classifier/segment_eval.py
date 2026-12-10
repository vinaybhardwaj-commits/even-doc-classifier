"""Evaluate segment.py. Usage: segment_eval.py [--key data/key_multiple.jsonl] [--ehrc-key data/key_ehrc.jsonl]
Boundary = start page of every document except the first page of the file. Prints counts only."""
import json, os, sys, collections, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from segment import segment
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")

def bounds(docs): return {d["start_page"] for d in docs} - {min(d["start_page"] for d in docs)}

def prf(rows):
    tp = fp = fn = exact = 0
    for pred, key in rows:
        p, k = bounds(pred), bounds(key); tp += len(p & k); fp += len(p - k); fn += len(k - p); exact += p == k
    pr = tp / (tp + fp) if tp + fp else 1.0; rc = tp / (tp + fn) if tp + fn else 1.0
    return {"files": len(rows), "tp": tp, "fp": fp, "fn": fn, "precision": round(pr, 3), "recall": round(rc, 3),
            "f1": round(2 * pr * rc / (pr + rc), 3) if pr + rc else 0, "exact_files": exact}

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--key", default=f"{D}/key_multiple.jsonl"); ap.add_argument("--ehrc-key", default=f"{D}/key_ehrc.jsonl"); a = ap.parse_args()
    lab = collections.defaultdict(list)
    for l in open(f"{D}/multiple_labels.jsonl"):
        r = json.loads(l); lab[r["doc"]].append({"page": r["page"], "cls": r["final"], "printed_title": r.get("printed_title", ""), "blank": None})
    allk = [json.loads(l) for l in open(a.key)]; keys = [k for k in allk if "documents" in k]; excluded = len(allk) - len(keys)
    out = {"multiple": {"key_rows_excluded_error": excluded}}
    for name, ts in (("titles_on", True), ("titles_off", False)):
        out["multiple"][name] = prf([(segment(lab[k["doc"]], title_split=ts), k["documents"]) for k in keys])
    out["multiple"]["key_docs_per_file_mean"] = round(sum(len(k["documents"]) for k in keys) / len(keys), 2)
    out["multiple"]["pred_docs_per_file_mean"] = round(sum(len(segment(lab[k["doc"]])) for k in keys) / len(keys), 2)
    out["multiple"]["key_single_doc_files"] = sum(len(k["documents"]) == 1 for k in keys)
    # EHRC paper files
    g = collections.defaultdict(list)
    for l in open(f"{D}/final_labels.jsonl"):
        r = json.loads(l); g[r["sha256"]].append({"page": r["page"], "cls": r["form_code"], "printed_title": "", "blank": r.get("blank")})
    cnt = collections.Counter(len(segment(v)) for v in g.values())
    multi = [v for v in g.values() if len({p["cls"] for p in v}) >= 3]
    out["ehrc"] = {"files": len(g), "segments_per_file": {str(k): cnt[k] for k in sorted(cnt)[:8]}, "files_ge9_segments": sum(c for k, c in cnt.items() if k >= 9),
                   "mean_segments_all": round(sum(k * c for k, c in cnt.items()) / len(g), 3), "files_ge3_codes": len(multi),
                   "mean_segments_ge3_codes": round(sum(len(segment(v)) for v in multi) / len(multi), 2)}
    ek = [json.loads(l) for l in open(a.ehrc_key)]
    out["ehrc"]["vs_label_key_40"] = prf([(segment(g[k["sha256"]]), k["documents"]) for k in ek])
    print(json.dumps(out, indent=1))
main()
