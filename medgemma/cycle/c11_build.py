"""C11 classifier set = C10's set (train/val/calib) + every verified label C10 did not use + V's ruling (22:30 17 Dec): handwritten backs of progress charts = PROGRESS_NOTE (the 96 rows C10 dropped are restored as PROGRESS_NOTE) + oversampling of the under-confident codes.
Sources of the extra rows (all verified, none single-model): r9/verified_form.jsonl (title_rule / continuation / ink, kept like r9_build.keep_verified) that are rendered on the Modal volume (r6 imgs) and not used by C10;
the 96 restored rows: Sonnet-blind == Opus-blind == HANDWRITTEN_NOTE_UNTITLED while the pipeline said PROGRESS_NOTE (V ruled chart backs = PROGRESS_NOTE), images in c10/imgs.
Split by FILE exactly as C10: a file in C10 train stays train; C10 val/calib files keep their split; new files 6% val / 20% calib (natural pages) / rest train. Extra rows also join calib so thin codes get their own thresholds.
Oversample (train only): every code in TARGETS gets distinct extra rows first (continuation before title_rule), then repeats of its rows up to MIN_ROWS, at most MAX_REP x its distinct rows. BLANK / SEPARATOR / HANDWRITTEN are balanced to the same size (contrastive triplet).
Exclusion guard on every written file. usage: python -m cycle.c11_build --c10cls ~/rcr/medgemma/c10/cls --out ~/rcr/medgemma/c11/cls"""
import argparse, collections, json, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C, exclusion as XL
from cycle.r9_build import row, keep_verified, BLANK
TARGETS = "HANDWRITTEN_NOTE_UNTITLED BLANK_OR_STRUCK_THROUGH OPD_RECORD IV_INFUSION_THERAPY LAB_REPORT_GENERIC ER_ASSESSMENT_AND_OBSERVATION MRD_DEFICIENCY_CHECKLIST PRE_POST_ANAESTHESIA_RECORD PROGRESS_NOTE LAB_HEMATOLOGY ER_INITIAL_ASSESSMENT_DISCHARGE XRAY_REPORT OUTSIDE_REPORT CROSS_CONSULT_REPLY EQUIPMENT_USAGE_LOG SEPARATOR_OR_NON_RECORD LAB_BIOCHEMISTRY".split()
TRIPLET = ["BLANK_OR_STRUCK_THROUGH", "SEPARATOR_OR_NON_RECORD", "HANDWRITTEN_NOTE_UNTITLED"]
MIN_ROWS, MAX_REP = 400, 3
def restored_pn(rcr):
    d = f"{rcr}/medgemma/c10"; rd = lambda n: {r["id"]: r for r in C.J(f"{d}/{n}")}
    P = {r["id"]: r for r in C.J(f"{rcr}/medgemma/r9/pipeline.jsonl")}; S, O = rd("sonnet_blind.jsonl"), rd("opus_blind.jsonl"); out = []
    for i, o in O.items():
        s, p = S.get(i), P.get(i)
        if s and p and o["form_code"] == s["form_code"] == "HANDWRITTEN_NOTE_UNTITLED" and p["form_code"] == "PROGRESS_NOTE" and not str(p.get("decided_by") or "").startswith("title_rule"):
            out.append(dict(id=i, form_code="PROGRESS_NOTE", blank=False, hospital=p.get("hospital")))
    return out
def build(c10cls, rcr=C.RCR, seed=11):
    rnd = random.Random(seed); X = XL.load(rcr); codes = set(C.codes())
    R = {n: [json.loads(l) for l in open(f"{c10cls}/{n}.jsonl")] for n in ("train", "val", "calib")}; sysm = R["train"][0]["system"]
    tf, vf, cf = ({r["file"] for r in R[n]} for n in ("train", "val", "calib")); vf -= tf; cf -= tf | vf
    used = {r["id"] for n in R for r in R[n]}
    V, _ = keep_verified(C.J(f"{rcr}/medgemma/r9/verified_form.jsonl")); have = {l.strip() for l in open(f"{rcr}/medgemma/r6/render_list.txt")}
    pn = restored_pn(rcr); pn_ids = {r["id"] for r in pn}; c10img = {l.strip() for l in open(f"{rcr}/medgemma/c10/pages.txt")}
    ex = []     # (row dict, image, source)
    for r in V:
        if r["id"] in used or r["id"] in pn_ids or r["id"] not in have or r["form_code"] not in codes: continue
        if X.hit(r["id"]): continue
        if r["verified_by"] == "title_rule" and r["form_code"] not in TARGETS: continue     # titled rows only for the codes we oversample (keeps the real-untitled share up; C10 had them via title_rule already)
        ex.append((dict(r), f"../../r6/imgs/{r['id']}.jpg", r["verified_by"]))
    for r in pn:
        if r["id"] in used or r["id"] not in c10img: continue
        ex.append((r, f"../../c10/imgs/{r['id']}.jpg", "blind_untitled"))
    XL.assert_clean(list({r["id"] for r, _, _ in ex}), X, "C11 extra rows")
    tr, va, cal = list(R["train"]), list(R["val"]), list(R["calib"])
    files = sorted({C.sha(r["id"]) for r, _, _ in ex} - tf - vf - cf); rnd.shuffle(files); nv, nc = int(len(files) * .06), int(len(files) * .20)
    fv, fc = vf | set(files[:nv]), cf | set(files[nv:nv + nc]); added = collections.Counter(); newtr = []
    for r, img, src in ex:
        f = C.sha(r["id"]); bl = True if r["form_code"] == BLANK else bool(r.get("blank")); rr = row(dict(r, blank=bl), img, sysm, "continuation" if src == "continuation" else src if src in ("ink", "blind_untitled") else "title_rule")
        if f in tf: tgt = "train"
        elif f in vf or f in fv: tgt = "val"
        elif (f in cf or f in fc) and src != "title_rule": tgt = "calib"     # calib stays natural-untitled-weighted as C10: no new titled rows (would make thresholds optimistic)
        else: tgt = "train"
        added[tgt, r["form_code"]] += 1
        (va if tgt == "val" else cal if tgt == "calib" else tr).append(rr)
        if tgt == "train": newtr.append(rr)
    # oversample train: distinct rows first are already added; then repeats (never title-masked copies)
    base = collections.defaultdict(list)
    for r in tr:
        if r["source"] != "title_masked": base[r["stratum"]].append(r)
    goal = {c: (600 if c in ("HANDWRITTEN_NOTE_UNTITLED", "SEPARATOR_OR_NON_RECORD") else MIN_ROWS) for c in TARGETS}
    rep = {}
    for c in TARGETS:
        n = len(base[c]); need = max(0, goal[c] - n); k = min(need, (MAX_REP - 1) * n) if n else 0
        if k: pool = base[c]; reps = [pool[i % len(pool)] for i in range(k)]; rnd.shuffle(pool); tr += reps; rep[c] = k
    rnd.shuffle(tr); XL.assert_clean(list({r["id"] for r in tr + va + cal}), X, "C11 classifier set")
    cnt = lambda rs: dict(collections.Counter(r["stratum"] for r in rs if r["source"] != "title_masked"))
    real = ("continuation", "blind_untitled", "review"); S = dict(train=len(tr), val=len(va), calib=len(cal), added={f"{k[0]}:{k[1]}": v for k, v in sorted(added.items())}, repeats=rep, restored_progress_note=len(pn),
         by_source_train=dict(collections.Counter(r["source"] for r in tr)), by_source_calib=dict(collections.Counter(r["source"] for r in cal)), real_untitled_share_train=round(sum(r["source"] in real for r in tr) / len(tr), 3),
         codes_train=len({r["stratum"] for r in tr}), train_by_target={c: sum(r["stratum"] == c for r in tr) for c in TARGETS}, calib_by_target={c: sum(r["stratum"] == c for r in cal) for c in TARGETS}, blank_rows_train=sum('"blank": true' in r["target"] for r in tr))
    return tr, va, cal, S
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--c10cls", required=True); ap.add_argument("--out", required=True); a = ap.parse_args()
    tr, va, cal, S = build(os.path.expanduser(a.c10cls)); X = XL.load(); out = os.path.expanduser(a.out)
    for n, rr in (("train", tr), ("val", va), ("calib", cal)): XL.write_jsonl(f"{out}/{n}.jsonl", rr, X, "C11 " + n)
    json.dump(S, open(out + "/summary.json", "w"), indent=1); print(json.dumps(S, indent=1))
if __name__ == "__main__": main()
