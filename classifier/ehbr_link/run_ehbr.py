"""Apply the EHBR linking uplift to a doclevel result set (offline except the Opus page confirm).
python -m classifier.ehbr_link.run_ehbr --files F --identity I --pages P --registry R --visits V --docs results_docs.jsonl --out DIR [--confirm-cap-usd N] [--objects obj_index.json]
Steps: uhidfix (uhid_not_found rescue, see uhidfix.py) -> propagate (in-admission) -> noreg (scored candidates; Opus page-read confirm when --confirm-cap-usd > 0) -> writes DIR/results_docs.jsonl (same schema,
existing blocks kept) and DIR/link_summary.json. Never writes outside DIR. Images are fetched read-only from the mirror bucket."""
import argparse, json, os, sys, io, threading
from collections import Counter
from ..identity import match as M
from ..resolver import config as C, documents as DOC, doclevel as DL
from ..resolver.registry import Registry
from . import propagate as P, noreg as NR, uhidfix as UF, runb_lifts as RL

NOREG_REASONS = {"no_uhid", "no_evidence", "nameless_no_verified_sibling"}


def jl(path): return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def unit_rows(files, ids, pages):
    by_sha = DOC.load_pages(*pages)
    return DOC.split(files, ids, by_sha)[1]


class PageImages:
    """unit sha ('<file sha>#<start>-<end>', 1-based pages, or a bare file sha) -> up to n JPEG bytes. Source PDFs come read-only from the mirror bucket."""
    def __init__(self, objects_json, local_dir=None, n=6):
        self.idx, self.local, self.n, self.cache, self.lk, self.bkt = (json.load(open(objects_json)) if objects_json else {}), local_dir, n, {}, threading.Lock(), None

    def pdf(self, sha):
        with self.lk:
            if sha in self.cache: return self.cache[sha]
        p = os.path.join(self.local or "", sha)
        if self.local and os.path.exists(p): data = open(p, "rb").read()
        else:
            if self.bkt is None:
                from google.cloud import storage
                self.bkt = storage.Client(project="clinical-infra").bucket("clinical-infra-mrd-drive-mirror")
            data = self.bkt.blob(self.idx[sha]).download_as_bytes()
        with self.lk:
            if len(self.cache) > 16: self.cache.pop(next(iter(self.cache)))
            self.cache[sha] = data
        return data

    def __call__(self, unit, n=None):
        import fitz
        from PIL import Image
        sha, _, rng = unit.partition("#")
        data = self.pdf(sha)
        out = []
        try:
            d = fitz.open(stream=data, filetype="pdf"); a, b = (map(int, rng.split("-")) if rng else (1, d.page_count))
            pms = [d[i - 1].get_pixmap(dpi=120) for i in range(a, min(b, a + (n or self.n) - 1) + 1)]
        except Exception: pms = [fitz.Pixmap(data)]
        for pm in pms:
            if pm.alpha or pm.n > 3: pm = fitz.Pixmap(fitz.csRGB, pm)
            im = Image.frombytes("RGB", (pm.width, pm.height), pm.samples); s = 1600 / max(im.size)
            if s < 1: im = im.resize((int(im.width * s), int(im.height * s)))
            bio = io.BytesIO(); im.save(bio, "JPEG", quality=85); out.append(bio.getvalue())
        return out


def run(a):
    os.makedirs(a.out, exist_ok=True)
    cfg = C.load_profile("ehbr")
    reg = Registry.from_files(a.registry, a.visits)
    ids = {j["sha256"]: j for j in M._read_rows(a.identity) if "error" not in j}
    files = M._read_rows(a.files)
    rows = unit_rows(files, ids, a.pages)
    recs = jl(a.docs)
    summ = {"documents": len(recs), "linked_before": sum(r["status"] == "linked" for r in recs),
            "unlinked_reasons_before": dict(Counter(DL.first_reason(r) for r in recs if r["status"] != "linked").most_common(15)),
            "double_linked_before": len(P.double_linked(recs))}
    confirm = None
    if a.confirm_cap_usd > 0:
        from ..resolver.adjudicate_bedrock import make_page_adjudicator
        from ..resolver.meter import Meter
        meter = Meter(a.confirm_cap_usd, os.path.join(a.out, "confirm_cost.json"))
        from ..resolver.stagecache import StageCache
        confirm = make_page_adjudicator(PageImages(a.objects, a.objects_dir), meter, cache=StageCache(os.path.join(a.out, "confirm_cache")), profile="bedrock", region="ap-south-1")
    recs, fx = UF.run(recs, rows, reg, cfg, confirm=confirm); summ["uhidfix"] = fx
    summ["linked_after_uhidfix"] = sum(r["status"] == "linked" for r in recs)
    recs, pn = P.propagate(recs, rows, reg, cfg); summ["propagate"] = pn
    summ["linked_after_propagate"] = sum(r["status"] == "linked" for r in recs)
    nr = Counter(); out = []
    file_who = P.file_individuals(recs)
    from concurrent.futures import ThreadPoolExecutor
    todo = [i for i, r in enumerate(recs) if r["status"] != "linked" and DL.first_reason(r) in NOREG_REASONS]
    def one(i):
        r = recs[i]
        who = file_who.get(r["file"], set())
        try: x = NR.resolve_noreg(r, rows.get(r["unit_sha256"]) or {"pages": []}, reg, cfg, confirm=confirm, hospital_uid=None)
        except Exception as e: x = dict(r, noreg="error:" + repr(e)[:80])
        if x["status"] == "linked" and (who and x["individual_id"] not in who or DL.audit(x, rows.get(x["unit_sha256"]) or {"pages": []}, reg, cfg, strict=True)):
            x = dict(r, candidates=x.get("candidates"), noreg="vetoed_file_or_audit")      # never link a file to two people, or against the audit
        return i, x
    with ThreadPoolExecutor(a.workers) as ex:
        for i, x in ex.map(one, todo): recs[i] = x; nr[x.get("noreg")] += 1
    summ["noreg_candidates_considered"] = len(todo); summ["noreg"] = dict(nr)
    summ["linked_after_noreg"] = sum(r["status"] == "linked" for r in recs)
    summ["double_linked_after"] = len(P.double_linked(recs))
    summ["unlinked_reasons_after"] = dict(Counter(DL.first_reason(r) for r in recs if r["status"] != "linked").most_common(15))
    if a.runb_docs:
        old_rows = unit_rows(files, {j["sha256"]: j for j in M._read_rows(a.identity_old) if "error" not in j}, a.pages) if a.identity_old else {}
        lf, ls = RL.lifts(recs, jl(a.runb_docs), rows, old_rows); summ.update(ls)
        with open(a.lifts_out or os.path.join(a.out, "runb_block_lifts.jsonl"), "w") as f:
            for x in lf: f.write(json.dumps(x, ensure_ascii=False, default=str) + "\n")
    with open(os.path.join(a.out, "results_docs.jsonl"), "w") as f:
        for r in recs: f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    json.dump(summ, open(os.path.join(a.out, "link_summary.json"), "w"), indent=1)
    print(json.dumps(summ, indent=1))


def main(argv=None):
    ap = argparse.ArgumentParser()
    for k in ("files", "identity", "registry", "docs", "out"): ap.add_argument("--" + k, required=True)
    ap.add_argument("--pages", required=True, action="append"); ap.add_argument("--visits"); ap.add_argument("--objects"); ap.add_argument("--objects-dir")
    ap.add_argument("--runb-docs"); ap.add_argument("--identity-old"); ap.add_argument("--lifts-out")
    ap.add_argument("--confirm-cap-usd", type=float, default=0.0); ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args(argv)
    run(a)


if __name__ == "__main__": main()
