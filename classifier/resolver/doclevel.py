"""Document-level linking run (offline, from caches). python -m classifier.resolver.doclevel --files f --identity i --registry r --pages p [--pages p2 ...]
[--visits v] --profile ehbr|batch [--top-folder] [--state-dir S] --out-dir D

Runs the same resolver (PATH A) and, for EHBR, PATH B + the A/B combine, twice: once per FILE (the baseline, as the pipeline runs it) and
once per DOCUMENT (documents.split). A document links on its own pages with the file's folder as context. A document the document run
could not link takes its file's baseline link only when nothing contradicts it on that document's pages (flag inherited_file_link).
Every linked document is then re-audited by independent checks (PATH B page checks, contact veto, relaxed page-mix rules).
Outputs: results_docs.jsonl, results_files.jsonl, baseline_files.jsonl, summary.json."""
import argparse, hashlib, json, os, sys
from collections import Counter, defaultdict
from ..identity import match as M
from . import config as C, ladder as L, evidence as E, folder_anchor as FA, documents as DOC, newborn as NB, restore as RS
from .registry import Registry

NO_EVIDENCE = {"no_uhid", "no_evidence", "nameless_no_verified_sibling"}      # NOT uhid_not_found: a printed number the registry lacks stays unlinked
CONTRADICTION_REASONS = {"a_b_conflict", "ab_disagree", "b_link_refused_a_mixed_identity"}


def _top(f): return (f.get("rel") or f["file"]).replace("\\", "/").split("/")[0]


def run_paths(files, ids, reg, cfg, hooks, ehbr, top_folder):
    """-> final records (one per entry of files), counts. PATH A (ladder) [+ PATH B + combine + twins for EHBR]."""
    A = [{"file": f["file"], "batch": f.get("batch") or f.get("folder") or "", "row": ids.get(f["sha256"]) or {"sha256": f["sha256"], "pages": []}} for f in files]
    recs_a, _ = L.Resolver(reg, cfg, *hooks).resolve(A)
    for r, f in zip(recs_a, files): r["sha256"] = f["sha256"]
    if not ehbr: return recs_a, {}
    bf = [{**f, "batch": _top(f)} if top_folder else f for f in files]
    recs_b = FA.link_b(bf, ids, reg)
    final, cnt = FA.combine(recs_a, recs_b)
    final, ntwin = FA.propagate_twins(final, bf)
    cnt["propagated_twins"] = ntwin
    return final, cnt


def first_reason(r):
    x = (r.get("reasons") or ["no_reason"])[0]
    return str(x).split(":", 1)[-1] if str(x)[:1] == "R" and ":" in str(x)[:4] else str(x)


# Outside the EHBR profile sex / age are SCORE features, not vetoes (the ladder never blocks on them there): a link they argue against is
# counted (SOFT_SEEN) and reported, not removed. In the EHBR profile (hard ah_* blocks) and before a document takes its file's link they veto.
SOFT = {"sex_contradiction", "age_contradiction"}
SOFT_NAME = {"name_disagrees"}      # PATH B's stricter name matcher (no page name agrees) is a veto only where PATH B runs (EHBR)
FOLDER_ONLY_RUNGS = {"FAMILY", "B-folder"}   # links whose only evidence is the folder: a page name that disagrees must unlink them (soft nowhere)
SOFT_SEEN = Counter()


def audit(rec, row, reg, cfg, strict=False, soft_out=None):
    """Independent re-check of one linked document. -> list of contradictions (empty = clean). A contradiction is what PATH B refuses
    for (folder_anchor.B_CONTRADICTIONS), a contact veto, or a page-mix inside the document. strict (used before a document takes a link
    from its file): ANY page name that does not agree with the patient also counts."""
    ind = reg.inds[rec["individual_id"]]
    ev = E.build(row, cfg["unknown_issuer_is_even"])
    v = FA.verify(ev, ind, reg, FA._cfg(cfg))
    bad = []
    soft = v["contra"] in SOFT and not (cfg.get("relaxed_conflicts") or strict)
    if soft:
        SOFT_SEEN[v["contra"]] += 1
        if soft_out is not None: soft_out.append(v["contra"])
    elif v["contra"]: bad.append(v["contra"])
    if v["name"] == "disagree" and (strict or v["why"] in FA.B_CONTRADICTIONS):
        if v["why"] in SOFT_NAME and rec.get("rung") in FOLDER_ONLY_RUNGS: bad.append("folder_only_name_disagrees")
        elif v["why"] in SOFT_NAME and v["contra"] == "age_contradiction" and "no_readable_uhid" in (rec.get("flags") or []): bad.append("no_uhid_name_and_age_disagree")
        elif v["why"] in SOFT_NAME and not (cfg.get("relaxed_conflicts") or strict):
            SOFT_SEEN[v["why"]] += 1
            if soft_out is not None: soft_out.append(v["why"])
        else: bad.append(v["why"])
    if E.page_conflicts(ev["pages"], cfg["near_miss_max_ops"], reg, ev["page_issuer"], relaxed=True): bad.append("page_mix")
    return bad


def online_for(offline_hooks, a):
    """R4 / R5 may call the models (shared USD cap, fresh cost file) for the units listed in --online-docs only; everything else is cache-only.
    Images: the unit's own pages (a split document's page range), fetched from the local object dir or the bucket."""
    from .adjudicate_bedrock import make_page_adjudicator
    from .crosscheck_vertex import make_page_confirmer
    from .stagecache import StageCache
    from .meter import Meter
    from .pageimages import _jpeg
    only = {l.strip() for l in open(a.online_docs) if l.strip()}
    objs = json.load(open(a.objects)); box = {}
    meter = Meter(a.cap_usd, os.path.join(a.state_dir, "cost_r4.json"))
    def fetch(sha):
        loc = os.path.expanduser(f"~/rcr/objects/{sha}")
        if os.path.exists(loc): return open(loc, "rb").read()
        if "b" not in box:
            from google.cloud import storage
            box["b"] = storage.Client(project=a.project).bucket(a.bucket)
        return box["b"].blob(objs[sha]).download_as_bytes()
    def images(unit, n=6):
        import fitz
        sha, _, rng = unit.partition("#")
        lo, hi = (int(x) for x in rng.split("-")) if rng else (1, n)
        cdir = os.path.join(a.state_dir, "img_units"); os.makedirs(cdir, exist_ok=True)
        c = os.path.join(cdir, unit.replace("#", "_") + "_{}.jpg"); out = []
        for i in range(min(n, hi - lo + 1)):
            if os.path.exists(c.format(i)): out.append(open(c.format(i), "rb").read()); continue
            break
        else: return out
        out = []
        try:
            d = fitz.open(stream=fetch(sha), filetype="pdf")
            for i in range(lo - 1, min(hi, d.page_count, lo - 1 + n)): out.append(_jpeg(d[i].get_pixmap(dpi=110), fitz))
        except Exception:
            try: out = [_jpeg(fitz.Pixmap(fetch(sha)), fitz)]
            except Exception: return []
        for i, b in enumerate(out): open(c.format(i), "wb").write(b)
        return out
    st = a.state_dir
    adj = make_page_adjudicator(images, meter, StageCache(os.path.join(st, "opus.jsonl")), profile=a.aws_profile)
    conf = make_page_confirmer(images, meter, StageCache(os.path.join(st, "gemini.jsonl")), project=a.project)
    def pick(on, off):
        def hook(evidence, candidates, ctx=None):
            return (on if ((ctx or {}).get("sha256") or (ctx or {}).get("file")) in only else off)(evidence, candidates, ctx=ctx)
        hook.wants_ctx = True
        return hook
    return (offline_hooks[0], pick(adj, offline_hooks[1]), pick(conf, offline_hooks[2]))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m classifier.resolver.doclevel")
    for k in ("files", "identity", "registry", "out-dir"): ap.add_argument("--" + k, required=True)
    ap.add_argument("--pages", action="append", required=True); ap.add_argument("--visits"); ap.add_argument("--profile", default="batch", choices=sorted(C.PROFILES))
    ap.add_argument("--top-folder", action="store_true"); ap.add_argument("--shards", type=int, default=1); ap.add_argument("--state-dir"); ap.add_argument("--hospital", default="")
    ap.add_argument("--online-docs", help="file of unit sha256s (one per line) whose R4 / R5 may call the models; every other unit stays cache-only")
    ap.add_argument("--objects", help="json {file sha256: bucket object}"); ap.add_argument("--bucket"); ap.add_argument("--project", default="clinical-infra")
    ap.add_argument("--aws-profile", default="page-classifier"); ap.add_argument("--cap-usd", type=float, default=0.0, help="hard cap over Bedrock + Vertex for the --online-docs calls")
    a = ap.parse_args(argv)
    ehbr = a.profile == "ehbr"
    os.makedirs(a.out_dir, exist_ok=True)
    cfg = C.load_profile(a.profile)
    reg = Registry.from_files(a.registry, a.visits)
    ids = {j["sha256"]: j for j in M._read_rows(a.identity) if "error" not in j}
    files = M._read_rows(a.files)
    hooks = (None, None, None)
    if a.state_dir:
        from .batch import build_hooks
        from .meter import Meter
        ns = argparse.Namespace(offline=True)
        hooks = build_hooks(ns, a.state_dir, Meter(0, None))
        if a.online_docs: hooks = online_for(hooks, a)
    pages = DOC.load_pages(*a.pages)
    # shards of whole folders (a folder is the unit of folder context), run one after the other to bound memory; same result as one run
    key = (lambda f: _top(f)) if a.top_folder else (lambda f: f.get("batch") or f.get("folder") or "")
    shard_of = lambda f: int(hashlib.md5(key(f).encode()).hexdigest(), 16) % max(1, a.shards)
    base, drec, units, uids, umap, nblank = [], [], [], {}, {}, 0
    bcnt, dcnt = Counter(), Counter()
    for k in range(max(1, a.shards)):
        part = [f for f in files if shard_of(f) == k]
        if not part: continue
        b, bc = run_paths(part, ids, reg, cfg, hooks, ehbr, a.top_folder)
        u, ui, um, nb = DOC.split(part, ids, pages)
        d, dc = run_paths(u, ui, reg, cfg, hooks, ehbr, a.top_folder)      # a split document has a new sha256: cached whole-file model answers do not apply to it
        base += b; drec += d; units += u; uids.update(ui); umap.update(um); nblank += nb; bcnt.update(bc); dcnt.update(dc)
        print(f"shard {k + 1}/{a.shards}: {len(part)} files, {len(u)} documents", file=sys.stderr, flush=True)
    base_by = {r["file"]: r for r in base}
    out_docs, audits = [], Counter()
    for u, r in zip(units, drec):
        info = umap[u["file"]]; b = base_by[info["file"]]
        r = {**r, "file": info["file"], "sha256": info["sha256"], "unit_sha256": u["sha256"], "doc": {"start": info["start"], "end": info["end"], "cls": info["cls"], "n_docs": info["n_docs"]}}
        row = uids.get(u["sha256"]) or {"pages": []}
        if r["status"] != "linked" and info["n_docs"] > 1 and b["status"] == "linked" and first_reason(r) not in CONTRADICTION_REASONS:
            if not audit(b, row, reg, cfg, strict=True):
                r.update(status="linked", patient_uhid=b["patient_uhid"], individual_id=b["individual_id"], rung=b.get("rung"), reasons=[], paths=b.get("paths", "A") + "+file")
                r["flags"] = sorted(set(r.get("flags", [])) | {"inherited_file_link"})
        if r["status"] == "linked" and NB.is_baby_record(reg.inds[r["individual_id"]]):
            # clinical ruling: during the mother's delivery admission the baby's pages belong to the MOTHER's chart; after discharge to the baby's
            ds = sorted(E.build(row, cfg["unknown_issuer_is_even"])["dates"])
            verdict, mom = NB.ruling(ds, reg.inds[r["individual_id"]], reg, cfg)
            if verdict == "mother":
                r.update(individual_id=mom["individual_id"], patient_uhid=mom.get("kx_uhid") or mom["individual_id"], flags=sorted(set(r.get("flags", [])) | {"newborn_in_mother_chart"}))
                audits["newborn_to_mother"] += 1
            elif verdict == "review":
                r.update(status="unresolved", patient_uhid=None, individual_id=None, reasons=["newborn_review_no_date_or_outside_window"])
                audits["newborn_review"] += 1
        if r["status"] == "linked":
            soft = []; bad = audit(r, row, reg, cfg, soft_out=soft)
            if bad:
                audits["contradicted_then_unlinked"] += 1
                if bad[0] == "folder_only_name_disagrees": audits["folder_only_name_disagrees"] += 1
                r["unlinked_from"] = r["individual_id"]
                r.update(status="unresolved", patient_uhid=None, individual_id=None, reasons=[bad[0] if bad[0] == "folder_only_name_disagrees" else "audit:" + bad[0]])
            else: r["soft_flags"] = sorted(set(soft))
            audits["linked_docs_audited"] += 1
        out_docs.append(r)
    restored = Counter()
    if cfg.get("restore_rules"):
        # documents the resolver left unlinked that the Opus drop-audit showed to be the folder's patient: see restore.py (each rule's conditions)
        for r in out_docs:
            if r["status"] == "linked": continue
            reason = first_reason(r).replace("audit:", "")
            ind = RS.folder_individual(r["file"], reg)
            if not ind or reason not in RS.RULES or (r.get("unlinked_from") and r["unlinked_from"] != ind["individual_id"]): continue
            rule = RS.decide(reason, E.build(uids.get(r["unit_sha256"]) or {"pages": []}, cfg["unknown_issuer_is_even"]), ind, reg)
            if not rule: continue
            r.update(status="linked", individual_id=ind["individual_id"], patient_uhid=ind["kx_uhid"], rung="RESTORE", reasons=[], restored_from=reason)
            r["flags"] = sorted(set(r.get("flags", [])) | {"restored_" + rule}); restored[rule] += 1
    by_file = defaultdict(list)
    for r in out_docs: by_file[r["file"]].append(r)
    # file as context: a document that is unlinked for want of evidence of its own (no readable UHID / name) joins the file's other
    # documents when they all name ONE patient and nothing on its pages disagrees with that patient
    for fname, ds in by_file.items():
        who = {d["individual_id"] for d in ds if d["status"] == "linked"}
        if len(ds) < 2 or len(who) != 1: continue
        src = next(d for d in ds if d["status"] == "linked")
        for d in ds:
            if d["status"] == "linked" or first_reason(d) not in NO_EVIDENCE: continue
            row = uids.get(d["unit_sha256"]) or {"pages": []}
            if audit(src, row, reg, cfg, strict=True): continue
            d.update(status="linked", patient_uhid=src["patient_uhid"], individual_id=src["individual_id"], rung="FILE", reasons=[])
            d["flags"] = sorted(set(d.get("flags", [])) | {"file_context_link"})
    files_out = []
    for f in files:
        ds = by_file[f["file"]]; ind = {d["individual_id"] for d in ds if d["status"] == "linked"}
        nl = sum(d["status"] == "linked" for d in ds)
        st = "linked" if nl == len(ds) and len(ind) == 1 else ("partial" if nl else "unresolved")
        files_out.append({"file": f["file"], "sha256": f["sha256"], "status": st, "docs": len(ds), "docs_linked": nl, "individuals": sorted(ind)})
    w = lambda name, rows: open(os.path.join(a.out_dir, name), "w").write("".join(json.dumps(r, default=str) + "\n" for r in rows))
    w("results_docs.jsonl", out_docs); w("results_files.jsonl", files_out); w("baseline_files.jsonl", base)
    # final contradiction audit over everything still linked (must be 0)
    final_bad = restored_audited = 0; SOFT_SEEN.clear()      # counted once per linked document below
    for r in out_docs:
        if r["status"] == "linked" and r.get("rung") == "RESTORE": restored_audited += bool(audit(r, uids.get(r["unit_sha256"]) or {"pages": []}, reg, cfg))
        elif r["status"] == "linked" and audit(r, uids.get(r["unit_sha256"]) or {"pages": []}, reg, cfg): final_bad += 1
    reasons = Counter(first_reason(r) for r in out_docs if r["status"] != "linked")
    breasons = Counter(first_reason(r) for r in base if r["status"] != "linked")
    split_files = len({v["file"] for v in umap.values() if v["n_docs"] > 1})
    S = {"profile": a.profile, "files": len(files), "documents": len(out_docs), "files_split_into_documents": split_files, "blank_documents_skipped": nblank,
         "baseline_files_linked": sum(r["status"] == "linked" for r in base), "baseline_counts": dict(bcnt),
         "files_linked_all_documents": sum(x["status"] == "linked" for x in files_out), "files_partially_linked": sum(x["status"] == "partial" for x in files_out),
         "files_with_any_document_linked": sum(x["status"] != "unresolved" for x in files_out),
         "documents_linked": sum(r["status"] == "linked" for r in out_docs), "documents_inherited_file_link": sum("inherited_file_link" in r.get("flags", []) for r in out_docs), "documents_file_context_link": sum("file_context_link" in r.get("flags", []) for r in out_docs),
         "doc_counts": dict(dcnt), "audit_unlinked_on_contradiction": audits["contradicted_then_unlinked"], "unlinked_folder_only_name_disagrees": audits["folder_only_name_disagrees"], "restored_by_rule": dict(restored), "restored_still_flagged_by_audit": restored_audited, "newborn_relinked_to_mother": audits["newborn_to_mother"], "newborn_unlinked_for_review": audits["newborn_review"], "soft_sex_age_disagreements_kept_linked": dict(SOFT_SEEN), "documents_linked_but_contradicted": final_bad,
         "top20_unlinked_reasons_documents": reasons.most_common(20), "baseline_unlinked_reasons_files": breasons.most_common(10)}
    json.dump(S, open(os.path.join(a.out_dir, "summary.json"), "w"), indent=1)
    print(json.dumps(S, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
