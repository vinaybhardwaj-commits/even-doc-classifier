"""python -m classifier.readextract run --pages pages.jsonl --labels labels.jsonl --out out.jsonl [--max-usd N]
pages.jsonl : {"id", "path", optional "file","page","printed_title","blank","doc_id","handwritten","kannada"}
labels.jsonl: {"id", "form_code" (EHRC form code or L1 class), optional "l1"}"""
import argparse, json, sys
from . import pipeline, router
from .cost import CostMeter, Limiter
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
    r.add_argument("--medgemma-gpu", default="A100", choices=["A100", "A10G", "L40S"])
    r.add_argument("--medgemma-read", default="", help="route reasons read by medgemma-ft, comma list of handwritten,kannada,printed,unknown")
    r.add_argument("--medgemma-extract", default="", help="classes extracted by medgemma-ft (no escalation), comma list e.g. LAB_REPORT,PRESCRIPTION")
    a = ap.parse_args(argv)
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
    res = pipeline.Runner(a.out, engines, meter, lim, flags=a.flags, docai=docai).run(pages, labels, l1s)
    json.dump(res, open(a.out + ".summary.json", "w"), indent=1)
    print(json.dumps(res))
    return 2 if res["stopped_on_budget"] else (1 if res["errors"] else 0)


if __name__ == "__main__":
    sys.exit(main())
