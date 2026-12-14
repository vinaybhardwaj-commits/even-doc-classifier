"""Title-based silver evaluation from the full v2 run.
Step 'build': normalise printed titles, count them, and (with --map) write taxonomy/title_map.csv for titles seen >=10 times.
Step 'eval' : accuracy of doc_type_flash vs the title-derived code on pages whose title maps to a code.
Title -> code is the modal doc_type across BOTH readings' agreed pages (flash==lite) for that title; ambiguous when the modal share < 0.8.
Titles seen >=10 times only. Generic form-title text only (titles containing digit runs of 4+ or name-like tokens are dropped)."""
import json, re, sys, glob, csv, collections, os
import v2_common as c
P = f"{c.H}/dataset/v2_preds"
rows = [json.loads(l) for f in sorted(glob.glob(P + "/task-*.jsonl")) for l in open(f)]
def norm(t):
    t = (t or "").upper(); t = re.sub(r"[^A-Z &/]", " ", t); return re.sub(r"\s+", " ", t).strip()
def generic(t):
    return 4 <= len(t) <= 60 and len(t.split()) <= 8
by = collections.defaultdict(list)
for r in rows:
    t = norm(r["printed_title"])
    if t and generic(t) and r["doc_type_flash"] and r["doc_type_lite"]: by[t].append(r)
# Independent lexical map: title equals/contains a taxonomy display name, code words or vendor variant (longest match, >=2 words or >=8 chars)
LEX = {}
for t_ in c.taxonomy():
    for v in [t_["display_name"], t_["canonical_code"].replace("_", " ")] + t_["vendor_variants_and_typos"].split("|"):
        v = norm(v)
        if len(v) >= 8 and "IMAGENNNN" not in v: LEX.setdefault(v, t_["canonical_code"])
GENERIC = {"OTHER", "CHECKLIST_OTHER", "BLANK_TEMPLATE", "MISCELLANEOUS_RECORD", "MRD_SCANNED_PAGE", "NON_PATIENT_ARTIFACT"}
def lexical(t):
    """Unique non-generic code whose taxonomy name/variant occurs in the title on word boundaries; None if none or several codes match."""
    codes_ = {code for v, code in LEX.items() if code not in GENERIC and re.search(r"(?<![A-Z])" + re.escape(v) + r"(?![A-Z])", t)}
    return next(iter(codes_)) if len(codes_) == 1 else None
M = {}
for t, rs in by.items():
    if len(rs) < 10: continue
    cnt = collections.Counter(r["doc_type_flash"] for r in rs if r["agree"]) or collections.Counter(r["doc_type_flash"] for r in rs)
    code, k = cnt.most_common(1)[0]; share = k / sum(cnt.values())
    lx = lexical(t); src = "lexical" if lx else "modal"
    M[t] = (lx or code, len(rs), share, share < 0.8, ";".join(f"{a}:{b}" for a, b in cnt.most_common(3)), src)
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "taxonomy", "title_map.csv")
with open(out, "w", newline="") as f:
    w = csv.writer(f); w.writerow(["normalised_title", "code", "n_pages", "modal_share", "ambiguous", "top_codes", "source"])
    for t, (code, n, sh, amb, top, src) in sorted(M.items(), key=lambda x: -x[1][1]): w.writerow([t, code, n, f"{sh:.2f}", int(amb), top, src])
print(f"{len(rows)} page rows, {len(by)} distinct titles, {len(M)} titles >=10, ambiguous {sum(v[3] for v in M.values())}")
# silver eval over all pages whose title maps to a code (unambiguous mapping only; ambiguous reported separately)
def ev(only_unamb, src=None):
    ok = collections.Counter(); n = collections.Counter(); conf = collections.Counter(); tot = 0; hit = 0
    for r in rows:
        t = norm(r["printed_title"])
        if t in M and r["doc_type_flash"] and (not only_unamb or not M[t][3]) and (src is None or M[t][5] == src):
            code = M[t][0]; n[code] += 1; tot += 1
            if r["doc_type_flash"] == code: ok[code] += 1; hit += 1
            else: conf[(code, r["doc_type_flash"])] += 1
    return tot, hit, n, ok, conf
tot, hit, n, ok, conf = ev(True)
print(f"SELF-CONSISTENCY silver (modal-derived map; inflated, not independent) (unambiguous titles): pages {tot}, flash agrees with title-derived code {hit/tot:.3f}")
tl, hl, nl, okl, confl = ev(False, "lexical")
print(f"INDEPENDENT SILVER (title -> code by taxonomy-name lexical match only, ambiguity ignored): pages {tl}, agreement {hl/tl:.3f}")
for code in sorted(nl, key=lambda k: -nl[k]): print(f"   lexical {code:34s} {nl[code]:6d} {okl[code]/nl[code]:.3f}")
print("top lexical confusions:"); [print(f"   {a} -> {b}: {k}") for (a, b), k in confl.most_common(8)]
t2, h2, *_ = ev(False); print(f"all mapped titles incl ambiguous: pages {t2}, agreement {h2/t2:.3f}")
print("per type (title-derived code, n, accuracy):")
for code in sorted(n, key=lambda k: -n[k]): print(f"   {code:36s} {n[code]:6d} {ok[code]/n[code]:.3f}")
print("top confusions (title code -> flash):"); [print(f"   {a} -> {b}: {k}") for (a, b), k in conf.most_common(15)]
