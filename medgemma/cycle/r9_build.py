"""Round-9 classifier set (verified labels only; exclusion guard on; key pages measured, never trained).
Sources: R8 titled rows (title_rule + their title-masked copies + ink blank), plus continuation rows (a titled form decides the untitled pages of its document) kept ONLY when the page's own pipeline label equals the document's titled form
(the segments are built from the pipeline's own class changes, so a differing page is a segment-merge artefact), plus review decisions (0 available: review/decisions/ is empty in the mirror).
Opus form_code agreement is NOT a source: the Opus read prompt is given the pipeline form_code (cycle/r9_inputs.py).
Untitled rows = continuation (x CONT_UP) + title_masked + review; titled rows are down-sampled until untitled >= 50% of train rows.
Split by FILE: val (training loop) and calib (natural pages: title_rule / continuation / ink, never masked) for the UNSURE thresholds.
usage: python -m cycle.r9_build --r8cls ~/rcr/medgemma/r8/cls --verified r9/verified_form.jsonl --have-r6 r6imgs.txt --have-r9 r9imgs.txt --out r9/cls"""
import argparse, collections, json, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C, exclusion as XL
BLANK = "BLANK_OR_STRUCK_THROUGH"
def keep_verified(rows):
    out, S = [], collections.Counter()
    for r in rows:
        if r["verified_by"] == "continuation":
            if r.get("teacher_form") != r["form_code"] or r["form_code"] == BLANK or r["form_code"] == "SEPARATOR_OR_NON_RECORD": S["continuation_dropped_page_label_differs"] += 1; continue
            S["continuation_kept"] += 1
        out.append(r)
    return out, dict(S)
def row(r, img, sysm, src):
    t = json.dumps({"form_code": r["form_code"], "blank": bool(r.get("blank")), "title_text": r.get("title_text") if src == "title_rule" else None}, ensure_ascii=False)
    return dict(id=r["id"], image=img, system=sysm, user="Process this page.", target=t, stratum=r["form_code"], file=C.sha(r["id"]), source=src)
def build(r8cls, verified, have_r6, have_r9, val_frac=0.06, cont_val_frac=0.30, cont_up=2, calib_titled=1500, seed=9, rcr=C.RCR):
    rnd = random.Random(seed); X = XL.load(rcr); sysm = json.loads(open(r8cls + "/train.jsonl").readline())["system"]
    r8 = [json.loads(l) for n in ("train", "val") for l in open(f"{r8cls}/{n}.jsonl")]
    r8_pages = {r["id"] for r in r8 if r["source"] != "title_masked"}
    cont = [r for r in verified if r["verified_by"] == "continuation" and r["form_code"] in set(C.codes())]
    cont_img = {}
    for r in cont:
        if r["id"] in have_r6: cont_img[r["id"]] = f"../../r6/imgs/{r['id']}.jpg"
        elif r["id"] in have_r9: cont_img[r["id"]] = f"../../r9/imgs/{r['id']}.jpg"
    cont = [r for r in cont if r["id"] in cont_img]
    files = sorted({C.sha(r["id"]) for r in r8} | {C.sha(r["id"]) for r in cont}); cfiles = sorted({C.sha(r["id"]) for r in cont}); rnd.shuffle(files); rnd.shuffle(cfiles)
    vf = set(files[:int(len(files) * val_frac)]) | set(cfiles[:int(len(cfiles) * cont_val_frac)])
    # calibration extras: natural titled pages not used in R8 training and not in a val/train file chosen above (their own files, held out)
    used_files = {C.sha(i) for i in r8_pages} | {C.sha(r["id"]) for r in cont}
    cand = [r for r in verified if r["verified_by"] == "title_rule" and r["id"] in have_r6 and r["id"] not in r8_pages and C.sha(r["id"]) not in used_files and r["form_code"] in set(C.codes())]
    rnd.shuffle(cand); extra = cand[:calib_titled]
    tr, va, cal = [], [], []
    for r in r8:
        (va if r["file"] in vf else tr).append(r)
        if r["file"] in vf and r["source"] != "title_masked": cal.append(r)
    for r in cont:
        rr = row(r, cont_img[r["id"]], sysm, "continuation")
        if C.sha(r["id"]) in vf: va.append(rr); cal.append(rr)
        else: tr += [rr] * cont_up
    for r in extra: cal.append(row(r, f"../../r6/imgs/{r['id']}.jpg", sysm, "title_rule"))
    # down-sample titled (title_rule + ink stay: ink is the blank set) until untitled >= 50% of train
    unt = [r for r in tr if r["source"] in ("title_masked", "continuation", "review")]; tit = [r for r in tr if r["source"] == "title_rule"]; oth = [r for r in tr if r["source"] not in ("title_masked", "continuation", "review", "title_rule")]
    maxt = max(0, len(unt) + 0 - len(oth))     # titled <= untitled - other so that untitled >= 50% of all rows
    sampled = False
    if len(tit) > maxt: rnd.shuffle(tit); tit = tit[:maxt]; sampled = True
    tr = unt + tit + oth; rnd.shuffle(tr)
    allr = tr + va + cal; XL.assert_clean(list({r["id"] for r in allr}), X, "round-9 classifier set")
    S = dict(train=len(tr), val=len(va), calib=len(cal), by_source_train=dict(collections.Counter(r["source"] for r in tr)), by_source_val=dict(collections.Counter(r["source"] for r in va)), by_source_calib=dict(collections.Counter(r["source"] for r in cal)),
             untitled_share_train=round(sum(r["source"] in ("title_masked", "continuation", "review") for r in tr) / max(1, len(tr)), 3), real_untitled_share_train=round(sum(r["source"] in ("continuation", "review") for r in tr) / max(1, len(tr)), 3),
             titled_downsampled=sampled, codes_train=len({r["stratum"] for r in tr}), continuation_unique_train=len({r["id"] for r in tr if r["source"] == "continuation"}), cont_up=cont_up, blank_rows=sum('"blank": true' in r["target"] for r in tr))
    return tr, va, cal, S
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--r8cls", required=True); ap.add_argument("--verified", required=True); ap.add_argument("--have-r6", required=True); ap.add_argument("--have-r9", default=""); ap.add_argument("--out", required=True); a = ap.parse_args()
    have = lambda p: {l.strip()[:-4] for l in open(p) if len(l.strip()) == 73} if p and os.path.exists(p) else set()
    v, S0 = keep_verified(list(C.J(a.verified))); tr, va, cal, S = build(os.path.expanduser(a.r8cls), v, have(a.have_r6), have(a.have_r9)); S.update(S0)
    os.makedirs(a.out, exist_ok=True); X = XL.load()
    for n, rr in (("train", tr), ("val", va), ("calib", cal)): XL.write_jsonl(f"{a.out}/{n}.jsonl", rr, X, "round-9 " + n)
    json.dump(S, open(a.out + "/summary.json", "w"), indent=1); print(json.dumps(S, indent=1))
if __name__ == "__main__": main()
