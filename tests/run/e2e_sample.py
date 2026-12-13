"""Local end-to-end reproduction of run-20261212b files through classifier.run.batch (no GCS writes, no model calls).
  python tests/run/e2e_sample.py build   SAMPLE_JSON ROOT [--with-rel]    # ROOT/inbox + ROOT/mirror stand in for the two buckets
  python tests/run/e2e_sample.py run     ROOT [WORK]          # runs `classifier.run.batch --local-root ROOT`
  python tests/run/e2e_sample.py compare ROOT RUNB_MANIFEST   # staged manifest vs run-b rows for the same documents
Inputs are the cached run-ehrc-v6 outputs (classification pages, identity cache, merged reads, registry / visits) under ~/rcr; the classify stage is REPLAYED from
run-ehrc-v6/classify/pages.jsonl (the models are not re-run), every other stage is the real code."""
import json, os, sys, shutil, collections
R = os.path.expanduser("~/rcr"); BATCH = "B20261213-E2EAAA"; HOSP = "EHRC"


def siblings(targets):
    """Files that share a Drive folder with a target and are on local disk (the resolver uses the folder as context; <= 12 per folder)."""
    fs = [json.loads(l) for l in open(f"{R}/run-ehrc-v6/ingest/files.jsonl")]; loc = {f.split(".")[0] for f in os.listdir(f"{R}/objects")}
    fold = lambda f: (f.get("folders") or [""])[0]
    mine = {fold(f) for f in fs if f["sha256"] in targets}; out = []
    for k in mine:
        sib = [f["sha256"] for f in fs if fold(f) == k]
        if len(sib) <= 12 and all(x in loc for x in sib): out += sib
    return sorted(set(out) - set(targets))


def build(sample, root, with_rel=False):
    targets = json.load(open(sample)); sample = targets + siblings(set(targets)); ing = {}
    for l in open(f"{R}/run-ehrc-v6/ingest/manifest.jsonl"):
        r = json.loads(l)
        if r["sha256"] in sample: ing[r["sha256"]] = r
    shutil.rmtree(root, ignore_errors=True)
    files = []
    for sha in sample:
        r = ing[sha]; os.makedirs(f"{root}/inbox/inbox/objects", exist_ok=True)
        shutil.copyfile(f"{R}/objects/{sha}", f"{root}/inbox/inbox/objects/{sha}.pdf")
        p0 = (r.get("paths") or [r["rel"]])[0]
        f = {"sha256": sha, "original_name": os.path.basename(p0), "bytes": r["size"], "ext": "pdf", "status": "received"}      # production shape: no rel (the upload tool never sends one)
        if with_rel: f["rel"] = p0                                                                                    # variant: the Drive path as object key (needs --trust-rel)
        files.append(f)
    os.makedirs(f"{root}/inbox/inbox/batches/{BATCH}")
    json.dump({"batch_id": BATCH, "operator": "e2e@example.invalid", "site": HOSP, "opened_at": "2026-12-13T00:00:00Z", "closed_at": "2026-12-13T00:01:00Z", "files": files},
              open(f"{root}/inbox/inbox/batches/{BATCH}/manifest.json", "w"))
    ref = f"{root}/mirror/ref/2026-12-13"; os.makedirs(ref + "/cohort")
    for src, dst in ((f"{R}/run-ehrc-v6/resolve/registry.csv", "registry.csv"), (f"{R}/run-ehrc-v6/resolve/visits.csv", "visits.csv"), (f"{R}/mrd_uid_map_1211.csv", "uid_map.csv"),
                     (f"{R}/filing-1212b/nomember_b.csv", "nomember_map.csv"), (f"{R}/filing-1212b/no_even_record_b.txt", "no_even_record.txt"), (f"{R}/mrd_dob_mobile_1212.csv", "dobmob.csv")):
        shutil.copyfile(src, f"{ref}/{dst}")
    for f in os.listdir(f"{R}/cohort"): shutil.copyfile(f"{R}/cohort/{f}", f"{ref}/cohort/{f}")
    open(f"{root}/mirror/ref/LATEST", "w").write("ref/2026-12-13/")
    open(f"{root}/with_rel", "w").write("1") if with_rel else None; json.dump(targets, open(f"{root}/sample.json", "w")); json.dump(sample, open(f"{root}/all.json", "w")); print("built", len(files), "files:", len(targets), "targets +", len(sample) - len(targets), "folder siblings")


def replay_classify(sample):
    def fn(ctx):
        from classifier.run.config import write_jsonl_atomic
        rows = [json.loads(l) for l in open(f"{R}/run-ehrc-v6/classify/pages.jsonl")]
        rows = [r for r in rows if r["sha256"] in sample]; write_jsonl_atomic(ctx.pages_jsonl, rows)
        return {"replayed_pages": len(rows), "source": "run-ehrc-v6/classify/pages.jsonl"}
    return fn


def run(root, work):
    sys.path[:0] = [os.getcwd(), os.path.join(os.getcwd(), "classifier")]
    from classifier.run import batch
    sample = set(json.load(open(f"{root}/all.json")))
    st = f"{work}/{BATCH}/out/resolve/state"      # the resolver's cached model answers (R4 Opus / family Gemini / issuer) of run-ehrc-v6: replayed, so no model call is made
    os.makedirs(st, exist_ok=True)
    for f in ("opus.jsonl", "gemini.jsonl", "issuer.jsonl"):
        if not os.path.exists(f"{st}/{f}"): shutil.copyfile(f"{R}/run-ehrc-v6/resolve/state/{f}", f"{st}/{f}")
    hooks = {"stage_fns": {"route": lambda ctx: {"skipped": "replayed run"}, "classify": replay_classify(sample)}}
    return batch.main(["--batch", BATCH, "--local-root", root, "--work-dir", work, "--max-usd", "0", "--decisions", "none", "--attempts", "1", "--hospitals", "EHRC",
                       "--identity-cache", f"{R}/run-ehrc-v6/identity_cache.jsonl", "--max-lanes-glob", f"{R}/filing-1212b/read-merged/ehrc_merged.jsonl"] + (["--trust-rel"] if os.path.exists(f"{root}/with_rel") else []), hooks=hooks)


def compare(root, runb, which="sample"):
    """Staged manifest of the batch vs run-b rows, for the 20 target files (sample.json) and for all files incl. folder siblings (all.json)."""
    shas = set(json.load(open(f"{root}/{which}.json")))
    new = [json.loads(l) for l in open(f"{root}/mirror/filing-staging/ehrc/batch-{BATCH}/manifest.jsonl")]
    new = [r for r in new if r["sha256"] in shas]
    old = [r for r in (json.loads(l) for l in open(runb)) if r["sha256"] in shas]
    N, O = {r["doc_id"]: r for r in new}, {r["doc_id"]: r for r in old}
    fields = ("status", "kx_uhid", "individual_uid", "form_code", "link_status", "ip_uid", "canonical_name", "read_pending", "medical_document_type", "doc_date", "page_count", "uid", "upload_uri")
    diffs = collections.Counter(); out = []
    for d in sorted(set(N) | set(O)):
        if d not in N or d not in O: diffs["doc_only_in_" + ("new" if d in N else "runb")] += 1; out.append((d, "only in " + ("new" if d in N else "run-b"), "")); continue
        for f in fields:
            if N[d].get(f) != O[d].get(f): diffs[f] += 1; out.append((d, f, f"{O[d].get(f)!r} -> {N[d].get(f)!r}"))
    print(json.dumps({"set": which, "files": len(shas), "documents_run_b": len(O), "documents_new": len(N), "documents_identical": len(set(N) & set(O)) - len({d for d, _, _ in out}), "diff_counts": dict(diffs),
                      "by_status_run_b": dict(collections.Counter(r["status"] for r in old)), "by_status_new": dict(collections.Counter(r["status"] for r in new))}, indent=1))
    for d, f, v in out: print(d[:22], f, v)


if __name__ == "__main__":
    c = sys.argv[1]
    if c == "build": build(sys.argv[2], sys.argv[3], "--with-rel" in sys.argv)
    elif c == "run": sys.exit(run(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "/tmp/ppb/e2e/work"))
    elif c == "compare": compare(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "sample")
