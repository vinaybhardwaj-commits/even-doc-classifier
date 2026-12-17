"""Phase 1.2: error taxonomy (counts only) on the worst-N pages of a stratum for one engine output vs the adjudicated OCR-200 reference.
  python medgemma/rb_err.py <engine_out_name> <stratum> [N=20]"""
import os, sys, json, re, collections, statistics as st
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from rapidfuzz import fuzz, process
from classifier.ocr import metrics as M
W = os.path.expanduser("~/rcr/ocr_bakeoff")
def main(name, strata, n=20):
    ref = {}
    for l in open(f"{W}/out/reference.jsonl"):
        d = json.loads(l)
        if "text" in d: ref[d["id"]] = d["text"]
    S = json.load(open(f"{W}/sample.json")); ids = [i for s in strata.split(",") for i in S[s] if i in ref]
    hyp = {}
    for l in open(f"{W}/out/{name}.text.jsonl"):
        d = json.loads(l); hyp[d["id"]] = d["text"]
    sc = sorted(((M.cer(hyp.get(i, ""), ref[i]), i) for i in ids), reverse=True)[:n]
    C = collections.Counter(); tot = collections.Counter()
    for cer, i in sc:
        R = [l.strip() for l in ref[i].split("\n") if l.strip()]; H = [l.strip() for l in hyp.get(i, "").split("\n") if l.strip()]
        tot["pages"] += 1; tot["ref_lines"] += len(R); tot["hyp_lines"] += len(H)
        if len(H) > 3 * max(1, len(R)): tot["pages_hyp_3x_longer"] += 1
        if not H: tot["pages_empty"] += 1
        if len(set(H)) < 0.5 * max(1, len(H)) and len(H) > 10: tot["pages_repeating"] += 1
        used = set(); pos = []
        for k, r in enumerate(R):
            b = process.extractOne(r, H, scorer=fuzz.ratio, score_cutoff=60) if H else None
            if not b: 
                C["missed_line"] += 1
                if k < max(2, 0.12 * len(R)): C["missed_header_line"] += 1
                elif k >= len(R) - max(2, 0.12 * len(R)): C["missed_footer_line"] += 1
                continue
            h, sc_, hi = b; used.add(hi); pos.append(hi)
            if sc_ < 98:
                dr, dh = re.findall(r"\d+", r), re.findall(r"\d+", h)
                if dr != dh: C["digit_error_line"] += 1
                elif re.sub(r"[\d\W]", "", r.lower()) != re.sub(r"[\d\W]", "", h.lower()): C["word_error_line"] += 1
                if re.search(r"\b(mg|ml|mcg|g|iu|%|mmol|mg/dl|g/dl)\b", r.lower()) and dr == dh and sc_ < 95: C["unit_error_line"] += 1
                if " | " in r and r.count("|") != h.count("|"): C["cell_count_mismatch_line"] += 1
        C["hallucinated_line"] += sum(1 for hi in range(len(H)) if hi not in used and not (process.extractOne(H[hi], R, scorer=fuzz.ratio, score_cutoff=60)))
        inv = sum(1 for a, b in zip(pos, pos[1:]) if b < a); C["order_inversions"] += inv
        if inv > 0.15 * max(1, len(pos)): tot["pages_column_order_suspect"] += 1
    print(name, strata, "worst", n, "cer range", round(sc[-1][0] * 100, 1), "-", round(sc[0][0] * 100, 1), "median of worst", round(st.median(c for c, _ in sc) * 100, 1))
    print(json.dumps(dict(tot), sort_keys=True)); print(json.dumps(dict(C), sort_keys=True))
if __name__ == "__main__":
    a = sys.argv; main(a[1], a[2], int(a[3]) if len(a) > 3 else 20)
