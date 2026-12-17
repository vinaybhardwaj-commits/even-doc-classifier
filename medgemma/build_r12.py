"""Round 12 (Kannada) label join: OUR scans whose full read contains Kannada script, with file-level 10% holdout (kn-own-holdout, eval only).
Targets are the existing full reads (never re-read a page):
  opus   : an Opus read (engine max-opus / bedrock-opus) with >= MIN_KN Kannada characters; target = that read (the longest Kannada one if several)
  agree  : no Opus read, but >= 2 independent non-Opus reads (different engine, text not byte-identical = not a copied file) agree on the Kannada text (kannada CER <= AGREE_CER); target = the read closest to the others
  (opus pages whose Sonnet read also agrees are tagged opus+agree in the mix, target still the Opus read)
Exclusion: every row passes cycle.exclusion (single list: kn100, EHRC/EHBR blind keys, EHBR key v2, OCR-200, bench). The holdout split is by FILE (sha) from a hash, so it is stable as pages arrive.
python medgemma/build_r12.py  -> ~/rcr/medgemma/r12/{own_train.jsonl, own_holdout.jsonl, render_list.txt, summary.json}   (re-run after the EHRC Opus reads finish)"""
import os, sys, json, glob, re, hashlib, collections
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cycle import exclusion as XL
from classifier.ocr import metrics as M
R = os.path.expanduser("~/rcr"); OUT = os.environ.get("R12_OUT", R + "/medgemma/r12")
MIN_KN = int(os.environ.get("R12_MIN_KN", "20")); AGREE_CER = float(os.environ.get("R12_AGREE_CER", "0.10"))
KN = re.compile(r"[ಀ-೿]"); sha = lambda i: i.rsplit("_", 1)[0]
nkn = lambda t: len(KN.findall(t or ""))
def J(p):
    for l in open(p, errors="ignore"):
        l = l.strip()
        if l.startswith("{"):
            try: yield json.loads(l)
            except Exception: pass
def norm_id(i):
    """ids are <sha64>_<page 4 digits>; the rx file and old runs use shorter/other forms -> keep only the canonical shape, others are dropped (fail closed)"""
    return i if re.fullmatch(r"[0-9a-f]{64}_\d{4}", i or "") else None
hkey = lambda s: hashlib.sha256(("r12-kn-own-holdout:" + s).encode()).hexdigest()
def prior_files():
    """files used to train rounds <= 7 (r7 + v4 sets, built from the volume copies); a holdout file must be outside them or r7 is not a fair baseline on it"""
    p = R + "/medgemma/r12/prior_train_files.txt"; return set(open(p).read().split()) if os.path.exists(p) else set()
def holdout_files(files, prior):
    """10% of our own Kannada FILES (by file, never by page), chosen by hash from files r7 never trained on (fall back to seen files only if too few unseen)"""
    files = sorted(files, key=hkey); n = max(1, round(0.1 * len(files))); un = [f for f in files if f not in prior]; return set((un + [f for f in files if f in prior])[:n])
def collect():
    reads = collections.defaultdict(dict)       # page -> {(engine, md5 of text): text}
    for f in sorted(glob.glob(R + "/teach/out_*.jsonl")):
        if "_id_" in os.path.basename(f) or os.path.basename(f) == "out_kn62.jsonl": continue     # identity-only runs; kn62 = kn100 reference pages (excluded anyway)
        for r in J(f):
            i = norm_id(r.get("page_id", "")); t = r.get("transcription")
            if i and isinstance(t, str) and nkn(t) >= MIN_KN: reads[i][(r.get("engine") or "?", hashlib.md5(t.encode()).hexdigest())] = t
    return reads
def build(out=OUT):
    reads = collect(); ex = XL.load(R); rows, drop = [], collections.Counter()
    for i, rs in sorted(reads.items()):
        if ex.hit(i): drop["excluded"] += 1; continue
        op = [(e, t) for (e, _), t in rs.items() if "opus" in e]; so = [(e, t) for (e, _), t in rs.items() if "opus" not in e]
        if op:
            e, t = max(op, key=lambda x: nkn(x[1])); mix = "opus"
            if any((M.kannada_cer(s, t) or 1) <= AGREE_CER for _, s in so): mix = "opus+agree"
        else:
            if len({e for e, _ in so}) < 2: drop["single_non_opus_read"] += 1; continue
            best = None
            for e, t in so:
                ag = [s for e2, s in so if e2 != e and (M.kannada_cer(s, t) or 1) <= AGREE_CER]
                if ag and (best is None or len(ag) > best[0]): best = (len(ag), e, t)
            if not best: drop["non_opus_disagree"] += 1; continue
            _, e, t = best; mix = "agree"
        rows.append(dict(id=i, file=sha(i), engine=e, mix=mix, kn_chars=nkn(t), transcription=t))
    XL.assert_clean([r["id"] for r in rows], ex, "round 12 own-scan Kannada pages")
    prior = prior_files(); H = holdout_files({r["file"] for r in rows}, prior)
    tr = [r for r in rows if r["file"] not in H]; ho = [dict(r, r7_seen=r["file"] in prior) for r in rows if r["file"] in H]
    assert not {r["file"] for r in tr} & {r["file"] for r in ho}
    XL.write_jsonl(out + "/own_train.jsonl", tr, ex, "r12 own train"); XL.write_jsonl(out + "/own_holdout.jsonl", ho, ex, "r12 own holdout")
    open(out + "/render_list.txt", "w").write("\n".join(r["id"] for r in rows) + "\n")
    S = dict(pages=len(rows), train=len(tr), holdout=len(ho), holdout_r7_unseen=sum(not r['r7_seen'] for r in ho), train_files=len({r["file"] for r in tr}), holdout_files=len({r["file"] for r in ho}), mix=dict(collections.Counter(r["mix"] for r in rows)),
             train_mix=dict(collections.Counter(r["mix"] for r in tr)), dropped=dict(drop), kn_chars_train=sum(r["kn_chars"] for r in tr), exclusion=ex.meta.get("sha256"), min_kn=MIN_KN, agree_cer=AGREE_CER)
    json.dump(S, open(out + "/summary.json", "w"), indent=1); print(json.dumps(S)); return S
if __name__ == "__main__": os.makedirs(OUT, exist_ok=True); build()
