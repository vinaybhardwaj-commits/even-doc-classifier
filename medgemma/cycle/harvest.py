"""(b) Trusted-label harvester. Trusted = title-rule pages; panel-unanimous pages (agreement >= --min-agreement, default 1.0); Opus-adjudicated pages (opus_vote / opus_adjudicator);
/review decisions (review/decisions/*.jsonl as written by classifier/review/decisions.py: {action:'form', sha256, page (1-based), form_code, ts, hospital}; later ts wins; the legacy {id, form_code, decision} shape is still read); new-form examples (jsonl {id, form_code}) after a catalogue update.
Never trained on: the blind sets, kn100, benches, and any file listed in --exclude (e.g. a new hospital's 200-page blind sample): exclusion is by FILE, so no page of such a file is harvested.
Review decisions override pipeline labels for the same page. BLANK pages are harvested explicitly (blank recall is the regression): --blank-runs = blank_run.py outputs ({id, blank, struck}, one file per voting model); a page voted blank by >= --min-blank-votes models (and a majority of its voters) becomes {form_code: BLANK_OR_STRUCK_THROUGH, blank: true, trust: blank_vote}; pipeline pages with blank == false and a trusted label are kept as explicit blank=false negatives; a review decision with BLANK_OR_STRUCK_THROUGH is blank. Output: trusted.jsonl rows {id, form_code, blank, title_text, trust, source} + trusted.summary.json.
usage: python -m cycle.harvest --pipeline a.jsonl [b.jsonl ...] [--review r.jsonl|dir] [--blank-runs v1.jsonl v2.jsonl] [--new-forms n.jsonl] [--exclude ids.txt] --out trusted.jsonl"""
import argparse, collections, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C
BLANK = "BLANK_OR_STRUCK_THROUGH"
def review_rows(path):
    """review/decisions export (file or dir of *.jsonl) -> [{id, form_code, decision, ts, hospital}]: the real shape (action form, 1-based page) and the legacy flat shape"""
    import glob
    fs = sorted(glob.glob(os.path.join(path, "*.jsonl"))) if os.path.isdir(path) else [path]; out = []
    for f in fs:
        for r in C.J(f):
            if r.get("action") == "form" and r.get("sha256") and isinstance(r.get("page"), int) and r["page"] >= 1:
                out.append(dict(id=f"{r['sha256']}_{r['page'] - 1:04d}", form_code=r.get("form_code"), decision="accept", ts=r.get("ts") or "", hospital=r.get("hospital")))
            elif r.get("action") is None and (r.get("id") or r.get("page_id")):
                out.append(dict(id=r.get("id") or r.get("page_id"), form_code=r.get("form_code"), decision=r.get("decision", "accept"), ts=r.get("ts") or "", hospital=r.get("hospital")))
    return sorted(out, key=lambda r: r["ts"])        # later decisions beat earlier ones
def blank_votes(files):
    """blank_run.py outputs -> {id: (blank votes, voters)}"""
    v = {}
    for f in files:
        for r in C.J(f):
            if "error" in r or "id" not in r: continue
            b, n = v.get(r["id"], (0, 0)); v[r["id"]] = (b + bool(r.get("blank") or r.get("struck")), n + 1)
    return v
TITLE = lambda d: str(d or "").startswith("title_rule")
OPUS = lambda d: str(d or "") in ("opus_vote", "opus_adjudicator")
def trust_of(r, min_agreement=1.0):
    d = r.get("decided_by")
    if TITLE(d): return "title_rule"
    if OPUS(d): return "opus_adjudicated"
    if str(d or "").startswith("panel") and r.get("agreement") is not None and float(r["agreement"]) >= min_agreement: return "panel_unanimous"
    return None
def harvest(pipeline_files, review_files=(), new_form_files=(), exclude_files=(), min_agreement=1.0, vocab=None, rcr=C.RCR, blank_run_files=(), min_blank_votes=2):
    from cycle import exclusion as XL
    vocab = set(vocab or C.codes()); XLIST = XL.load(rcr, extra=tuple(exclude_files)); ex = XLIST.files; bl = XLIST.pages; rows = {}; rej = collections.Counter()
    def ok(i, fc, row=None):
        if i in bl or XLIST.hit(row if row else i): rej["excluded_file_or_blind"] += 1; return False
        if fc not in vocab or fc == "UNSURE": rej["code_not_in_catalogue"] += 1; return False
        return True
    for f in pipeline_files:
        for r in C.J(f):
            i = r.get("id") or r.get("page_id"); fc = r.get("form_code"); t = trust_of(r, min_agreement)
            if not i or not fc: continue
            if not t: rej["not_trusted_" + str(r.get("decided_by"))] += 1; continue
            if ok(i, fc, r): rows[i] = dict(id=i, form_code=fc, blank=(False if r.get("blank") is False else r.get("blank")), title_text=r.get("title_text"), trust=t, source=os.path.basename(f))
    over = 0; nbv = 0
    for f in review_files:
        for r in review_rows(f):
            i = r["id"]; fc = r.get("form_code")
            if r["decision"] == "reject" or not fc: rej["review_rejected_or_empty"] += 1; continue
            if ok(i, fc, r):
                over += i in rows and rows[i]["trust"] != "review" and rows[i]["form_code"] != fc
                rows[i] = dict(id=i, form_code=fc, blank=(fc == BLANK) or (rows.get(i, {}).get("blank") if rows.get(i, {}).get("form_code") == fc else None), title_text=rows.get(i, {}).get("title_text"), trust="review", source=os.path.basename(f))
    votes = blank_votes(blank_run_files)
    for i, (b, n) in votes.items():            # explicit blank harvest: a majority of >= min_blank_votes voting models; review decisions already in rows win
        if b >= min_blank_votes and b * 2 > n:
            if rows.get(i, {}).get("trust") == "review": continue
            if ok(i, BLANK): rows[i] = dict(id=i, form_code=BLANK, blank=True, title_text=None, trust="blank_vote", source="blank_runs"); nbv += 1
    for f in new_form_files:
        for r in C.J(f):
            i = r.get("id"); fc = r.get("form_code")
            if i and fc and ok(i, fc, r): rows[i] = dict(id=i, form_code=fc, blank=r.get("blank"), title_text=r.get("title_text"), trust="new_form", source=os.path.basename(f))
    S = dict(trusted=len(rows), blank_true=sum(r.get("blank") is True for r in rows.values()), blank_false=sum(r.get("blank") is False for r in rows.values()), blank_votes_used=nbv, blank_voted_pages=len(votes), by_trust=dict(collections.Counter(r["trust"] for r in rows.values())), codes=len({r["form_code"] for r in rows.values()}), review_overrode_pipeline=over,
             rejected=dict(rej), excluded_files=len(ex), excluded_pages=len(bl), min_agreement=min_agreement)
    return rows, S
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--pipeline", nargs="+", required=True); ap.add_argument("--review", nargs="*", default=[]); ap.add_argument("--new-forms", nargs="*", default=[])
    ap.add_argument("--exclude", nargs="*", default=[]); ap.add_argument("--blank-runs", nargs="*", default=[]); ap.add_argument("--min-blank-votes", type=int, default=2); ap.add_argument("--min-agreement", type=float, default=1.0); ap.add_argument("--out", required=True); a = ap.parse_args()
    rows, S = harvest(a.pipeline, a.review, a.new_forms, a.exclude, a.min_agreement, blank_run_files=a.blank_runs, min_blank_votes=a.min_blank_votes)
    from cycle import exclusion as XL; XL.write_jsonl(a.out, rows.values(), XL.load(extra=tuple(a.exclude)), "harvested trusted set")
    json.dump(S, open(a.out + ".summary.json", "w"), indent=1); print(json.dumps(S))
