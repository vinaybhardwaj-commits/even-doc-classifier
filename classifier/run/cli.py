import argparse, sys
from .config import Ctx, HOSPITALS, READERS, STAGES, DEFAULT_STAGES
from . import orchestrator, catalogue_learn


def parse_readers(s):
    out = []
    for r in [x.strip() for x in (s or "").split(",") if x.strip()]:
        if r not in READERS: raise SystemExit(f"unknown reader {r!r}; choose from {READERS}")
        if r not in out: out.append(r)
    return [r for r in out if r != "bedrock"] + (["bedrock"] if "bedrock" in out else [])      # bedrock (paid) always last


def parse_stages(s):
    if not s: return list(DEFAULT_STAGES)
    out = [x.strip() for x in s.split(",") if x.strip()]; bad = [x for x in out if x not in STAGES]
    if bad: raise SystemExit(f"unknown stage(s): {bad}; choose from {STAGES}")
    return [x for x in STAGES if x in out]


DEFAULT_DECISIONS = "gs://clinical-infra-mrd-drive-mirror/review/decisions/"


def build_parser():
    a = argparse.ArgumentParser(prog="python -m classifier.run", description="Chained pipeline: " + " > ".join(STAGES) + ". Re-run the same command to resume.")
    a.add_argument("--source", required=True, help="local manifest jsonl, gs://bucket/prefix[/manifest.jsonl], or a directory of files")
    a.add_argument("--hospital", required=True, choices=sorted(HOSPITALS)); a.add_argument("--out", required=True)
    a.add_argument("--max-usd", type=float, default=0.0, help="0 = no paid model calls"); a.add_argument("--readers", default="", help="comma list from " + ",".join(READERS))
    a.add_argument("--stages", help="comma list from " + ",".join(STAGES)); a.add_argument("--force", default="", help="comma list of stages to rerun")
    a.add_argument("--student", action="store_true"); a.add_argument("--student-run"); a.add_argument("--student-thresholds")
    a.add_argument("--max-lanes-glob"); a.add_argument("--modal-ft-glob"); a.add_argument("--identity-cache"); a.add_argument("--registry"); a.add_argument("--visits")
    a.add_argument("--resolver-profile", default=None, help="resolver profile name; default = resolver BATCH_PROFILE (same as run-batch), EHBR = the ehbr profile"); a.add_argument("--resolver-path"); a.add_argument("--resolver-online", action="store_true"); a.add_argument("--objects-dir"); a.add_argument("--seed-dir")
    a.add_argument("--decisions", default=DEFAULT_DECISIONS, help="human review decisions the resolver reads as overrides (dir or gs:// prefix); default " + DEFAULT_DECISIONS)
    a.add_argument("--no-decisions", action="store_true", help="resolve without human review decisions")
    a.add_argument("--novelty-proposals", action="store_true", help="paid Opus title proposals (needs --max-usd > 0)")
    a.add_argument("--filing-dir", help="stage `file`: write the filing package under this local dir (dry run, no GCS access at all) instead of gs://clinical-infra-mrd-drive-mirror/filing-staging/")
    a.add_argument("--filing-limit", type=int, help="stage `file`: only the first N files (sorted by sha256; with --filing-dir only files whose object is on local disk)")
    a.add_argument("--filing-uid-map", help="stage `file`: CSV kx_uhid,individual_uid,member_uid,account_uid,membership_id (Even ids; our data has none). Linked documents without a row are staged under _unmapped, with no Firestore docs")
    a.add_argument("--filing-synthetic-uids", action="store_true", help="stage `file`: invent stable dry-run Even ids (only with --filing-dir; refused for a GCS run)")
    a.add_argument("--filing-app-bucket", help="stage `file`: app-data bucket for upload_uri. Required for a GCS run (a local --filing-dir dry run may omit it and gets a marked placeholder)")
    a.add_argument("--cohort-dir", help="stage `file`: directory of KX / db13 export files (kx_ip_admissions*, kx_discharge_summar*, kx_ot_notes*, even_membership*, even_programmes*, care_manager_calls*, surgery_cases*) for the cohort block; absent -> those keys are null")
    a.add_argument("--filing-prefix", help="stage `file`: staging folder (default filing-staging/<HOSP>); must start with filing-staging/, e.g. filing-staging/ehrc/run-20261212a")
    a.add_argument("--shard", help="stage `file`: i/n works only the files with int(sha256[:8],16) %% n == i and writes manifest.shard-<i>of<n>.jsonl; `merge` then builds manifest.jsonl, events, summary, indexes from all shards")
    a.add_argument("--skip-staged", action="store_true", help="stage `file`: do not fetch / split / upload files whose documents are all already in the staging prefix (resume of the same inputs and code; reads only the small json)")
    a.add_argument("--restage-meta", action="store_true", help="stage `file`: keep PDFs already in the staging prefix; rebuild A / B preview / sidecars / text from the current inputs (e.g. after the read stage); md5 and sha come from the staged A / B")
    a.add_argument("--filing-nomember-map", help="stage `file`: CSV kx_uhid,individual_uid of Even individuals with no account / member: their PDFs are staged under members/<ind>/ with no A / B (flag no_membership)")
    a.add_argument("--filing-no-even-record", help="stage `file`: file of kx_uhids with no Even individual at all: kept out of the package under _no_even_record/ (+ no_even_record.csv)")
    a.add_argument("--filing-target", choices=["even-prod"], help="stage `file`: default --filing-app-bucket for a target (even-prod -> even-prod-app-data)")
    a.add_argument("--promote-catalogue", metavar="DEST", help="after the run, copy learned catalogue versions from <out>/catalogue into DEST (e.g. taxonomy/versions); never automatic")
    return a


def build_ctx(a, confirmer_factory=None):
    c = Ctx(out=a.out, hospital=a.hospital, source=a.source, max_usd=a.max_usd, readers=parse_readers(a.readers), stages=parse_stages(a.stages), student=a.student,
            student_run=a.student_run, student_thresholds=a.student_thresholds, max_lanes_glob=a.max_lanes_glob, modal_ft_glob=a.modal_ft_glob,
            identity_cache=a.identity_cache, registry=a.registry, visits=a.visits, resolver_path=a.resolver_path, resolver_offline=not a.resolver_online,
            objects_dir=a.objects_dir, seed_dir=a.seed_dir, decisions=None if a.no_decisions else a.decisions, resolver_profile=a.resolver_profile or ("ehbr" if a.hospital == "EHBR" else "batch"))
    c.novelty_proposals = a.novelty_proposals      # not a Ctx field (config.py untouched); read with getattr
    c.filing_dir, c.filing_limit, c.filing_uid_map, c.filing_synthetic_uids, c.filing_app_bucket, c.filing_target = a.filing_dir, a.filing_limit, a.filing_uid_map, a.filing_synthetic_uids, a.filing_app_bucket, a.filing_target      # not Ctx fields; read with getattr
    c.filing_prefix = getattr(a, "filing_prefix", None)
    c.filing_nomember_map, c.filing_no_even_record = getattr(a, "filing_nomember_map", None), getattr(a, "filing_no_even_record", None)
    c.filing_restage_meta = getattr(a, "restage_meta", False)
    c.filing_shard, c.filing_skip_staged = getattr(a, "shard", None), getattr(a, "skip_staged", False)
    c.cohort_dir = getattr(a, "cohort_dir", None)      # not a Ctx field; read with getattr
    c.novelty_confirm = None
    if a.novelty_proposals:                         # Gemini second opinion for the Opus proposals; None when it cannot be built (novelty then makes no paid call)
        try: c.novelty_confirm = (confirmer_factory or catalogue_learn.make_gemini_confirmer)(c)
        except Exception as e: c.log(f"novelty: no confirmer ({type(e).__name__})")
    return c


def main(argv=None, hooks=None):
    a = build_parser().parse_args(argv); ctx = build_ctx(a, (hooks or {}).get("confirmer_factory"))
    ok, _ = orchestrator.run(ctx, force=parse_stages(a.force) if a.force else [], hooks=hooks)
    if a.promote_catalogue:
        ctx.log(f"promoted catalogue versions: {catalogue_learn.promote(ctx, a.promote_catalogue)}")
    return 0 if ok else 1


if __name__ == "__main__": sys.exit(main())
