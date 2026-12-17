"""C10 classifier set: R9's titled (title_rule), continuation and ink rows (title-masked copies dropped: real untitled rows replace them) + the C10 verified untitled labels (blind Sonnet/Opus x pipeline, cycle.c10_verify).
Split by FILE, consistent with R9: a file that is in R9 train stays train; R9 val files -> val; files only in R9 calib -> calib; new files: 6% val, 20% calib, rest train. Calib rows are natural pages only.
Images of the new rows: ../../c10/imgs/<id>.jpg (Modal volume /data/c10/imgs, rendered by mrd_render). Exclusion guard on every written file.
usage: python -m cycle.c10_build --r9cls ~/rcr/medgemma/r9/cls --verified ~/rcr/medgemma/c10/verified_untitled.jsonl --out ~/rcr/medgemma/c10/cls"""
import argparse, collections, json, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C, exclusion as XL
from cycle.r9_build import row, BLANK
def build(r9cls, verified, seed=10):
    rnd = random.Random(seed); X = XL.load(); codes = set(C.codes())
    R = {n: [json.loads(l) for l in open(f"{r9cls}/{n}.jsonl")] for n in ("train", "val", "calib")}; sysm = R["train"][0]["system"]
    keep = lambda rs: [r for r in rs if r["source"] != "title_masked"]
    seen, tr = set(), []
    for r in keep(R["train"]):
        if r["source"] == "continuation":
            if r["id"] in seen: continue
            seen.add(r["id"])
        tr.append(r)
    va, cal = keep(R["val"]), keep(R["calib"]); trf = {r["file"] for r in R["train"]}; vf = {r["file"] for r in R["val"]}; cf = {r["file"] for r in R["calib"]} - trf - vf
    used = {r["id"] for r in tr + va + cal}; new = [r for r in C.J(verified) if r["form_code"] in codes and r["id"] not in used]
    files = sorted({C.sha(r["id"]) for r in new} - trf - vf - cf); rnd.shuffle(files); nv, nc = int(len(files) * .06), int(len(files) * .20)
    fv, fc = vf | set(files[:nv]), cf | set(files[nv:nv + nc])
    for r in new:
        f = C.sha(r["id"]); bl = True if r["form_code"] == BLANK else bool(r.get("blank"))
        rr = row(dict(r, blank=bl), f"../../c10/imgs/{r['id']}.jpg", sysm, "blind_untitled")
        if f in trf: tr.append(rr)
        elif f in fv: va.append(rr)
        elif f in fc: cal.append(rr)
        else: tr.append(rr)
    rnd.shuffle(tr); XL.assert_clean(list({r["id"] for r in tr + va + cal}), X, "C10 classifier set")
    real = ("continuation", "blind_untitled", "review")
    S = dict(train=len(tr), val=len(va), calib=len(cal), by_source_train=dict(collections.Counter(r["source"] for r in tr)), by_source_val=dict(collections.Counter(r["source"] for r in va)), by_source_calib=dict(collections.Counter(r["source"] for r in cal)),
             real_untitled_share_train=round(sum(r["source"] in real for r in tr) / len(tr), 3), codes_train=len({r["stratum"] for r in tr}), blank_rows_train=sum('"blank": true' in r["target"] for r in tr))
    assert S["real_untitled_share_train"] >= .5, S
    return tr, va, cal, S
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--r9cls", required=True); ap.add_argument("--verified", required=True); ap.add_argument("--out", required=True); a = ap.parse_args()
    tr, va, cal, S = build(os.path.expanduser(a.r9cls), os.path.expanduser(a.verified)); X = XL.load(); out = os.path.expanduser(a.out)
    for n, rr in (("train", tr), ("val", va), ("calib", cal)): XL.write_jsonl(f"{out}/{n}.jsonl", rr, X, "C10 " + n)
    json.dump(S, open(out + "/summary.json", "w"), indent=1); print(json.dumps(S, indent=1))
if __name__ == "__main__": main()
