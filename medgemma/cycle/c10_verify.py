"""C10 step 1c: pass-2 selection and the verified untitled labels. The pipeline label is read ONLY here (after the blind passes), never by c10_blind.
  python -m cycle.c10_verify select --dir ~/rcr/medgemma/c10 [--sanity 200 --seed 10]   -> opus_pages.txt (Sonnet-blind != pipeline, plus a random sanity sample of agreeing pages)
  python -m cycle.c10_verify verify --dir ~/rcr/medgemma/c10                              -> verified_untitled.jsonl + verify.summary.json
A page is verified when two independent sources agree: Sonnet-blind == pipeline (rule S=P), Opus-blind == Sonnet-blind (O=S), Opus-blind == pipeline (O=P). Everything else is dropped. UNSURE never counts as a label.
Blank: only set when both agreeing sources said the same blank value on the pages they agree on (else None)."""
import argparse, collections, json, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C, exclusion as X
def load(d):
    P = {r["id"]: r for r in C.J(os.path.expanduser("~/rcr/medgemma/r9/pipeline.jsonl"))}
    rd = lambda n: {r["id"]: r for r in C.J(f"{d}/{n}")} if os.path.exists(f"{d}/{n}") else {}
    return P, rd("sonnet_blind.jsonl"), rd("opus_blind.jsonl")
def select(d, sanity=50, seed=10):
    P, S, _ = load(d); freq = collections.Counter(P[i]["form_code"] for i in S); dis = sorted((i for i, s in S.items() if s["form_code"] != P[i]["form_code"]), key=lambda i: (-freq[P[i]["form_code"]], i));   # most common untitled page types first (budget-limited Opus pass)
    agree = sorted(i for i, s in S.items() if s["form_code"] == P[i]["form_code"] and s["form_code"] != "UNSURE")
    san = random.Random(seed).sample(agree, min(sanity, len(agree))); ids = san + dis      # sanity sample first (50), then disagreements by page-type frequency
    open(f"{d}/opus_pages.txt", "w").write("\n".join(ids) + "\n"); json.dump(dict(disagree=len(dis), sanity=len(san)), open(f"{d}/opus_pages.summary.json", "w")); return len(dis), len(san)
def verify(d):
    P, S, O = load(d); ex = X.load(); out, cnt = [], collections.Counter()
    for i, p in P.items():
        if str(p.get("decided_by") or "").startswith("title_rule"): continue
        s, o = S.get(i), O.get(i)
        if not s: cnt["no_sonnet"] += 1; continue
        pf, sf, of = p["form_code"], s["form_code"], o["form_code"] if o else None
        rule = None
        if sf == pf and sf != "UNSURE": rule = "S=P"
        elif o and of == sf and sf != "UNSURE": rule = "O=S"
        elif o and of == pf and pf != "UNSURE": rule = "O=P"
        if o and not rule: cnt["dropped_all_three_differ"] += 1
        elif not rule: cnt["dropped_disagree_no_opus"] += 1
        if rule == "O=S" and sf == "OUTSIDE_REPORT" and pf != "OUTSIDE_REPORT": cnt["dropped_refuter_altius_outside"] += 1; rule = None      # refuter 17 Dec: in-house Altius pages read as outside by both (no Altius ruling in the blind prompt)
        elif rule == "O=S" and sf == "HANDWRITTEN_NOTE_UNTITLED" and pf == "PROGRESS_NOTE": cnt["dropped_refuter_progress_note_convention"] += 1; rule = None   # convention question left to V
        if rule:
            code = {"S=P": sf, "O=S": sf, "O=P": pf}[rule]
            srcs = [x for x in (s, o) if x and x["form_code"] == code]
            bl = {x.get("blank") for x in srcs} | ({p.get("blank")} if rule != "O=S" and p.get("blank") is not None else set())
            out.append(dict(id=i, form_code=code, rule=rule, blank=(list(bl)[0] if len(bl) == 1 else None), hospital=p.get("hospital"))); cnt[rule] += 1
    X.assert_clean(out, ex, "C10 verified untitled labels")
    with open(f"{d}/verified_untitled.jsonl", "w") as f:
        for r in out: f.write(json.dumps(r) + "\n")
    san = [i for i in O if i in S and S[i]["form_code"] == P[i]["form_code"]]; sa = sum(O[i]["form_code"] == P[i]["form_code"] for i in san)
    dis = [i for i in O if i in S and S[i]["form_code"] != P[i]["form_code"]]
    summ = dict(sonnet_rows=len(S), opus_rows=len(O), counts=dict(cnt), verified=len(out), sanity_agreeing_pages_opus=len(san), sanity_opus_agrees=sa, sanity_rate=(sa / len(san) if san else None),
                opus_on_disagreements=len(dis), opus_eq_sonnet=sum(O[i]["form_code"] == S[i]["form_code"] for i in dis), opus_eq_pipeline=sum(O[i]["form_code"] == P[i]["form_code"] for i in dis),
                by_code=dict(collections.Counter(r["form_code"] for r in out).most_common(15)), by_hospital=dict(collections.Counter(r["hospital"] for r in out)))
    json.dump(summ, open(f"{d}/verify.summary.json", "w"), indent=1); print(json.dumps(summ, indent=1))
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["select", "verify"]); ap.add_argument("--dir", default="~/rcr/medgemma/c10"); ap.add_argument("--sanity", type=int, default=50); ap.add_argument("--seed", type=int, default=10); a = ap.parse_args(); d = os.path.expanduser(a.dir)
    print(select(d, a.sanity, a.seed)) if a.cmd == "select" else verify(d)
