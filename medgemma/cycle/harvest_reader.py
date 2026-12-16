"""Track R (reader) data harvest, planned with item (b): Opus-quality read labels only (TRAINING-CYCLE amendment 13 Dec). Every Opus read the pipeline still pays for becomes training data, so the paid share shrinks each round.
Accepted: rows whose engine/model is an Opus model ({id|page_id, engine|model, transcription|text, fields, identity}; pipeline read outputs, ~/rcr/teach/out_NN.jsonl Max-lane transcriptions) and review corrections ({id, transcription|fields, corrected_by}).
Refused: Sonnet / other engines (they cap the reader at Sonnet's errors), pages in the exclusion list or in a file holding a blind page, rows without a transcription. Dedupe by page: review correction > Opus adjudicated/second-read agreed > single Opus read.
Output: reader_trusted.jsonl rows {id, engine, trust, has_fields, has_identity, script} + summary (counts by trust, script, page family when given). Text is NOT copied: the rows reference the source file, so the output carries no page text.
usage: python -m cycle.harvest_reader --reads a.jsonl [b.jsonl ...] [--review-corrections c.jsonl] --out reader_trusted.jsonl"""
import argparse, collections, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C, exclusion as XL
OPUS = re.compile(r"opus", re.I)
def script_of(text):
    kn = bool(re.search("[ಀ-೿]", text or "")); en = bool(re.search("[A-Za-z]{3}", text or "")); return "bilingual" if kn and en else ("kannada" if kn else "english")
def harvest_reader(read_files, correction_files=(), rcr=C.RCR, exclude_files=()):
    ex = XL.load(rcr, extra=tuple(exclude_files)); rows = {}; rej = collections.Counter()
    def ok(i, row=None):
        if not i: rej["no_id"] += 1; return False
        if ex.hit(row if row else i): rej["excluded_blind_page_or_file"] += 1; return False
        return True
    for f in read_files:
        for r in C.J(f):
            i = r.get("id") or r.get("page_id"); eng = str(r.get("engine") or r.get("model") or ""); tx = r.get("transcription") or r.get("text")
            if not OPUS.search(eng): rej["not_opus:" + (eng.split("-")[0] or "none")[:12]] += 1; continue
            if not tx: rej["no_transcription"] += 1; continue
            if ok(i, r) and rows.get(i, {}).get("trust") != "review_correction":
                adj = bool(r.get("adjudicated") or r.get("second_read_agreed")); rows[i] = dict(id=i, engine=eng, trust="opus_adjudicated" if adj else "opus_single_read", has_fields=bool(r.get("fields")), has_identity=bool(r.get("identity")), script=script_of(tx), source=os.path.basename(f))
    for f in correction_files:
        for r in C.J(f):
            i = r.get("id") or r.get("page_id"); tx = r.get("transcription") or r.get("text")
            if ok(i, r) and (tx or r.get("fields")): rows[i] = dict(id=i, engine="human_review", trust="review_correction", has_fields=bool(r.get("fields")), has_identity=bool(r.get("identity")), script=script_of(tx), source=os.path.basename(f))
    S = dict(pages=len(rows), by_trust=dict(collections.Counter(r["trust"] for r in rows.values())), by_script=dict(collections.Counter(r["script"] for r in rows.values())), with_fields=sum(r["has_fields"] for r in rows.values()), rejected=dict(rej), excluded_pages=len(ex.pages), excluded_files=len(ex.files))
    return rows, S
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--reads", nargs="+", required=True); ap.add_argument("--review-corrections", nargs="*", default=[]); ap.add_argument("--exclude", nargs="*", default=[]); ap.add_argument("--out", required=True); a = ap.parse_args()
    rows, S = harvest_reader(a.reads, a.review_corrections, exclude_files=a.exclude)
    XL.write_jsonl(a.out, rows.values(), XL.load(extra=tuple(a.exclude)), "reader harvest set")
    json.dump(S, open(a.out + ".summary.json", "w"), indent=1); print(json.dumps(S))
