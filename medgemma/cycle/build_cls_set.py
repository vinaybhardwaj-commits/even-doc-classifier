"""(c1) Classifier-only training set from trusted.jsonl (harvest output). Rows: system = classification prompt (closed vocabulary), target = {"form_code","blank","title_text"} only; no transcription, no extraction, no identity.
Per-code cap CAP + K*sqrt(n-CAP) (default 300 + 3*sqrt); blank pages kept first; UNSURE rows only from --unsure (page ids an Opus referee could not place; capped at --unsure-frac of the set, default 5%) so UNSURE is learned
as a calibrated answer, not as a fallback. Validation split by FILE. Blank pages are up-weighted (repeated BLANK_UP times in train only). Hard assertion (cycle.exclusion.assert_clean, LeakError): no blind/eval page and no page of a file holding one. Images are referenced as ../../<img-dir>/<id>.jpg (rendered pages already on the Modal volume); run mrd_synth.py::build_cls
to check the images exist and write /data/<out>/{train,val}.jsonl.
usage: python -m cycle.build_cls_set trusted.jsonl --out DIR [--unsure ids.txt] [--exclude ids.txt] [--img-dir r6/imgs]"""
import argparse, collections, json, math, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C
NO_CAP = {"BLANK_OR_STRUCK_THROUGH"}      # blank recall is the regression: every trusted blank page is kept
def build(trusted, unsure_ids=(), exclude_files=(), cap=300, k=3.0, unsure_frac=0.05, val_files=0.05, blank_up=3, img_dir="r6/imgs", seed=8, vocab=None, rcr=C.RCR):
    vocab = vocab or C.codes(); sysm = C.cls_system(vocab); from cycle import exclusion as XL; XLIST = XL.load(rcr, extra=tuple(exclude_files)); ex = XLIST.files; bl = XLIST.pages; rnd = random.Random(seed)
    rows = [r for r in trusted if r["form_code"] in vocab and r["form_code"] != "UNSURE"]; by = collections.defaultdict(list)
    for r in rows: by[r["form_code"]].append(r)
    keep = []
    for c, v in by.items():
        rnd.shuffle(v); v.sort(key=lambda r: not r.get("blank")); n = len(v); keep += v if (n <= cap or c in NO_CAP) else v[:int(cap + k * math.sqrt(n - cap))]
    uns = [dict(id=i, form_code="UNSURE", blank=False, title_text=None, trust="unsure_referee") for i in unsure_ids]; rnd.shuffle(uns); uns = uns[:int(len(keep) * unsure_frac / (1 - unsure_frac))]
    allr = [r for r in keep + uns if C.sha(r["id"]) not in ex and r["id"] not in bl]
    XL.assert_clean([r["id"] for r in keep + uns], XLIST, "classifier training set") if (keep or uns) else None; assert len(allr) == len(keep) + len(uns), "an excluded/blind page reached the training set"
    files = sorted({C.sha(r["id"]) for r in allr}); rnd.shuffle(files); vf = set(files[:max(1, int(len(files) * val_files))]); tr, va = [], []
    for r in allr:
        tgt = json.dumps({"form_code": r["form_code"], "blank": bool(r.get("blank")), "title_text": r.get("title_text")}, ensure_ascii=False)
        for _ in range(1 if C.sha(r["id"]) in vf or not r.get("blank") else blank_up): (va if C.sha(r["id"]) in vf else tr).append(dict(id=r["id"], image=f"../../{img_dir}/{r['id']}.jpg", system=sysm, user="Process this page.", target=tgt, stratum=r["form_code"], file=C.sha(r["id"]), source=r["trust"]))
    S = dict(train=len(tr), val=len(va), codes=len({r["stratum"] for r in tr}), unsure_rows=sum(r["stratum"] == "UNSURE" for r in tr), blank_rows=sum('"blank": true' in r["target"] for r in tr), blank_unique=len({r["id"] for r in tr if '"blank": true' in r["target"]}), blank_up=blank_up,
             by_trust=dict(collections.Counter(r["source"] for r in tr)), cap=f"{cap}+{k}*sqrt")
    return tr, va, S
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("trusted"); ap.add_argument("--out", required=True); ap.add_argument("--unsure"); ap.add_argument("--exclude", nargs="*", default=[]); ap.add_argument("--img-dir", default="r6/imgs"); a = ap.parse_args()
    t = list(C.J(a.trusted)); u = [l.strip() for l in open(a.unsure)] if a.unsure else []; tr, va, S = build(t, u, a.exclude, img_dir=a.img_dir); os.makedirs(a.out, exist_ok=True)
    for n, rr in (("train", tr), ("val", va)): open(f"{a.out}/{n}.jsonl", "w").write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rr))
    json.dump(S, open(a.out + "/summary.json", "w"), indent=1); print(json.dumps(S))
