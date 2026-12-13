"""(b) Trusted-label harvester. Trusted = title-rule pages; panel-unanimous pages (agreement >= --min-agreement, default 1.0); Opus-adjudicated pages (opus_vote / opus_adjudicator);
/review decisions (review/decisions/ exported to local jsonl: {id|page_id, form_code, decision accept|correct|reject}); new-form examples (jsonl {id, form_code}) after a catalogue update.
Never trained on: the blind sets, kn100, benches, and any file listed in --exclude (e.g. a new hospital's 200-page blind sample): exclusion is by FILE, so no page of such a file is harvested.
Review decisions override pipeline labels for the same page. Output: trusted.jsonl rows {id, form_code, blank, title_text, trust, source} + trusted.summary.json.
usage: python -m cycle.harvest --pipeline a.jsonl [b.jsonl ...] [--review r.jsonl] [--new-forms n.jsonl] [--exclude ids.txt] --out trusted.jsonl"""
import argparse, collections, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C
TITLE = lambda d: str(d or "").startswith("title_rule")
OPUS = lambda d: str(d or "") in ("opus_vote", "opus_adjudicator")
def trust_of(r, min_agreement=1.0):
    d = r.get("decided_by")
    if TITLE(d): return "title_rule"
    if OPUS(d): return "opus_adjudicated"
    if str(d or "").startswith("panel") and r.get("agreement") is not None and float(r["agreement"]) >= min_agreement: return "panel_unanimous"
    return None
def harvest(pipeline_files, review_files=(), new_form_files=(), exclude_files=(), min_agreement=1.0, vocab=None, rcr=C.RCR):
    vocab = set(vocab or C.codes()); ex = C.excluded_files(exclude_files, rcr); bl = C.blind_ids(rcr); rows = {}; rej = collections.Counter()
    def ok(i, fc):
        if i in bl or C.sha(i) in ex: rej["excluded_file_or_blind"] += 1; return False
        if fc not in vocab or fc == "UNSURE": rej["code_not_in_catalogue"] += 1; return False
        return True
    for f in pipeline_files:
        for r in C.J(f):
            i = r.get("id") or r.get("page_id"); fc = r.get("form_code"); t = trust_of(r, min_agreement)
            if not i or not fc: continue
            if not t: rej["not_trusted_" + str(r.get("decided_by"))] += 1; continue
            if ok(i, fc): rows[i] = dict(id=i, form_code=fc, blank=r.get("blank"), title_text=r.get("title_text"), trust=t, source=os.path.basename(f))
    over = 0
    for f in review_files:
        for r in C.J(f):
            i = r.get("id") or r.get("page_id"); dec = r.get("decision", "accept"); fc = r.get("form_code")
            if not i or dec == "reject" or not fc: rej["review_rejected_or_empty"] += 1; continue
            if ok(i, fc):
                over += i in rows and rows[i]["form_code"] != fc
                rows[i] = dict(id=i, form_code=fc, blank=rows.get(i, {}).get("blank"), title_text=rows.get(i, {}).get("title_text"), trust="review", source=os.path.basename(f))
    for f in new_form_files:
        for r in C.J(f):
            i = r.get("id"); fc = r.get("form_code")
            if i and fc and ok(i, fc): rows[i] = dict(id=i, form_code=fc, blank=r.get("blank"), title_text=r.get("title_text"), trust="new_form", source=os.path.basename(f))
    S = dict(trusted=len(rows), by_trust=dict(collections.Counter(r["trust"] for r in rows.values())), codes=len({r["form_code"] for r in rows.values()}), review_overrode_pipeline=over,
             rejected=dict(rej), excluded_files=len(ex), min_agreement=min_agreement)
    return rows, S
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--pipeline", nargs="+", required=True); ap.add_argument("--review", nargs="*", default=[]); ap.add_argument("--new-forms", nargs="*", default=[])
    ap.add_argument("--exclude", nargs="*", default=[]); ap.add_argument("--min-agreement", type=float, default=1.0); ap.add_argument("--out", required=True); a = ap.parse_args()
    rows, S = harvest(a.pipeline, a.review, a.new_forms, a.exclude, a.min_agreement)
    with open(a.out, "w") as f:
        for r in rows.values(): f.write(json.dumps(r, ensure_ascii=False) + "\n")
    json.dump(S, open(a.out + ".summary.json", "w"), indent=1); print(json.dumps(S))
