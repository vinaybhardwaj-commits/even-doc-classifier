"""Classifier scorecard: form-type accuracy against the blind Opus truth (student/data/manifest.jsonl blind_truth), on the blind pages a model has been run on.
usage: score_cls.py <out_name> [...]   (out files ~/rcr/medgemma/r5/out_<name>.jsonl); 'pipeline' = the current pipeline label on the same pages.
Per set: all pages / pages the title rule decided / pages it did NOT decide (panel_cheap, panel_full, opus_vote); UNSURE counts as not answered.
BLANK = truth form BLANK_OR_STRUCK_THROUGH; blank recall/precision use the form_code BLANK_OR_STRUCK_THROUGH or blank=true."""
import json, sys, os, collections
R = os.path.expanduser("~/rcr")
M = {d["key"]: d for d in map(json.loads, open(R + "/student/data/manifest.jsonl")) if d["blind"]}
def J(p): return {r["id"]: r for r in map(json.loads, open(p)) if r.get("id")}
def card(pred, ids, title):
    n = len(ids); ans = [i for i in ids if pred[i].get("form_code") not in (None, "UNSURE")]; ok = [i for i in ans if pred[i]["form_code"] == M[i]["blind_truth"]]
    tb = [i for i in ids if M[i]["blind_truth"] == "BLANK_OR_STRUCK_THROUGH"]; pb = [i for i in ids if pred[i].get("form_code") == "BLANK_OR_STRUCK_THROUGH" or pred[i].get("blank") is True]
    tp = [i for i in pb if i in tb]
    return f"{title:34s} n={n:3d} acc(all, UNSURE=wrong) {len(ok)/n*100:5.1f}%  answered {len(ans)/n*100:5.1f}%  UNSURE {100-len(ans)/n*100:4.1f}%  acc|answered {len(ok)/max(len(ans),1)*100:5.1f}%  blank recall {len(tp)}/{len(tb)} precision {len(tp)}/{len(pb)}"
if __name__ == "__main__":
    for nm in sys.argv[1:]:
        if nm == "pipeline": pred = {k: dict(form_code=d["form_code"]) for k, d in M.items()}; ids = None
        else: pred = J(f"{R}/medgemma/r5/out_{nm}.jsonl"); ids = None
        ids = [k for k in M if k in pred]
        print(f"== {nm}  (pages run: {len(ids)} of {len(M)} blind)")
        for t, sel in (("all", lambda i: True), ("title rule decided", lambda i: M[i]["decided_by"].startswith("title_rule")), ("NOT decided by title rule", lambda i: not M[i]["decided_by"].startswith("title_rule"))):
            g = [i for i in ids if sel(i)]
            if g: print("  " + card(pred, g, t))
