"""python -m classifier.readextract run --pages pages.jsonl --labels labels.jsonl --out out.jsonl [--max-usd N]
pages.jsonl : {"id", "path", optional "file","page","printed_title","blank","doc_id","handwritten","kannada"}
labels.jsonl: {"id", "form_code" (EHRC form code or L1 class), optional "l1"}"""
import argparse, json, sys
from . import pipeline, pipeline21, router, batch as bt
from .cost import BudgetExceeded, CostMeter, Limiter
from .engines import Bedrock, Gemini, DocAIFallback, MedGemmaFT


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m classifier.readextract")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--pages", required=True); r.add_argument("--labels", required=True); r.add_argument("--out", required=True)
    r.add_argument("--max-usd", type=float, default=None, help="stop when spent (including earlier runs in --out) would exceed this")
    r.add_argument("--profile", default="page-classifier", help="AWS profile for Bedrock")
    r.add_argument("--region", default="ap-south-1")
    r.add_argument("--concurrency", type=int, default=24, help="global cap across all engines")
    r.add_argument("--flags", choices=["auto", "none"], default="auto", help="auto: page fields, label hints, else Gemini Flash yes/no; none: unknown -> Sonnet")
    r.add_argument("--docai-fallback", action="store_true", help="use Document AI only when the primary reader fails (needs DOCAI_PROCESSOR_ID)")
    r.add_argument("--medgemma-key", default=None, help='enable engine "medgemma-ft": model dir on the mrd-medgemma volume, e.g. ft/e4b-v1')
    r.add_argument("--medgemma-gpu", default="A100", choices=["A100", "L40S"])
    r.add_argument("--medgemma-read", default="", help="route reasons read by medgemma-ft, comma list of handwritten,kannada,printed,unknown")
    r.add_argument("--medgemma-extract", default="", help="classes extracted by medgemma-ft (no escalation), comma list e.g. LAB_REPORT,PRESCRIPTION")
    r.add_argument("--legacy", action="store_true", help="v2 behaviour: separate READ and EXTRACT calls (no combined call, no cheap reader)")
    r.add_argument("--cheap", action="store_true", help="try the Gemini Flash first reader (QC-gated) on typed pages before Sonnet. OFF by default: the 200-page bench says its accepted pages are not within 1 point of Sonnet")
    b = sub.add_parser("batch", help="Bedrock batch inference for the backlog")
    b.add_argument("step", choices=["prepare", "submit", "poll", "ingest"])
    b.add_argument("--work", required=True, help="directory for shards + batch.json")
    b.add_argument("--enable-batch", action="store_true", help="required: batch needs an S3 bucket and a service role that this account does not have yet (docs/BEDROCK-BATCH-IAM.md)")
    b.add_argument("--cheap", action="store_true", help="prepare: finish typed pages the Flash reader accepts in real time (off by default)")
    b.add_argument("--pages"); b.add_argument("--labels"); b.add_argument("--out")
    b.add_argument("--bucket"); b.add_argument("--role-arn"); b.add_argument("--max-usd", type=float, default=None)
    b.add_argument("--profile", default="page-classifier"); b.add_argument("--region", default="ap-south-1")
    b.add_argument("--concurrency", type=int, default=24)
    a = ap.parse_args(argv)
    if a.cmd == "batch":
        return batch_main(a)
    meter = CostMeter(a.max_usd, pipeline.prior_spend(a.out))
    lim = Limiter(a.concurrency)
    kw = dict(limiter=lim, meter=meter)
    engines = {"sonnet": Bedrock("sonnet", profile=a.profile, region=a.region, **kw), "opus": Bedrock("opus", profile=a.profile, region=a.region, **kw), "gflash": Gemini(**kw)}
    if a.medgemma_key:
        engines["medgemma-ft"] = MedGemmaFT(key=a.medgemma_key, gpu=a.medgemma_gpu, **kw)
        router.OVERRIDES["read"] = {x: "medgemma-ft" for x in a.medgemma_read.split(",") if x}
        router.OVERRIDES["extract"] = {x: ("medgemma-ft", None) for x in a.medgemma_extract.split(",") if x}
    docai = DocAIFallback(**kw) if a.docai_fallback else None
    pages = pipeline.read_jsonl(a.pages)
    lab = pipeline.read_jsonl(a.labels)
    labels = {x["id"]: x.get("form_code") or x.get("l1") for x in lab}
    l1s = {x["id"]: x["l1"] for x in lab if x.get("l1")}
    R = pipeline.Runner if a.legacy else pipeline21.Runner21
    kw2 = {} if a.legacy else {"cheap": a.cheap}
    res = R(a.out, engines, meter, lim, flags=a.flags, docai=docai, **kw2).run(pages, labels, l1s)
    json.dump(res, open(a.out + ".summary.json", "w"), indent=1)
    print(json.dumps(res))
    return 2 if res["stopped_on_budget"] else (1 if res["errors"] else 0)


def batch_main(a):
    if not a.enable_batch:
        print(bt.IAM_HELP + "\nPass --enable-batch once that exists.", file=sys.stderr)
        return 3
    import boto3
    try: from classifier.aws_federation import session as _bsess
    except ImportError: from aws_federation import session as _bsess
    sess = _bsess(profile_name=a.profile)
    bmeter = CostMeter(a.max_usd, pipeline.prior_spend(a.out) if a.out else 0.0)
    b = bt.Batch(a.work, pipeline.load_image, s3=sess.client("s3", region_name=a.region), bedrock=sess.client("bedrock", region_name=a.region), meter=bmeter)
    if a.step == "prepare":
        meter, lim = CostMeter(a.max_usd, pipeline.prior_spend(a.out)), Limiter(a.concurrency)
        kw = dict(limiter=lim, meter=meter)
        engines = {"sonnet": Bedrock("sonnet", profile=a.profile, region=a.region, **kw), "opus": Bedrock("opus", profile=a.profile, region=a.region, **kw), "gflash": Gemini(**kw)}
        lab = pipeline.read_jsonl(a.labels)
        deferred = []
        runner = pipeline21.Runner21(a.out, engines, meter, lim, defer=deferred, cheap=a.cheap)
        res = runner.run(pipeline.read_jsonl(a.pages), {x["id"]: x.get("form_code") or x.get("l1") for x in lab}, {x["id"]: x["l1"] for x in lab if x.get("l1")})
        print(json.dumps({"realtime": res, "batch": b.prepare(deferred)}))
    elif a.step == "submit":
        try:
            print(json.dumps(b.submit(a.bucket, a.role_arn)))
        except BudgetExceeded as e:
            print(f"stopped on --max-usd: {e}", file=sys.stderr)
            return 2
        except bt.BatchNotPermitted as e:
            print(str(e), file=sys.stderr)
            return 3
    elif a.step == "poll":
        print(json.dumps(b.poll()))
    else:
        meter, lim = CostMeter(a.max_usd, pipeline.prior_spend(a.out)), Limiter(a.concurrency)
        kw = dict(limiter=lim, meter=meter)
        engines = {"sonnet": Bedrock("sonnet", profile=a.profile, region=a.region, **kw), "opus": Bedrock("opus", profile=a.profile, region=a.region, **kw)}
        runner = pipeline21.Runner21(a.out, engines, meter, lim, cheap=False)
        with open(a.out, "a", encoding="utf-8") as f:
            runner.f = f
            print(json.dumps(b.ingest(runner, runner.write)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
