"""Second read (Sonnet) and referee (Opus) for pages the title rule did not decide. Run on a Bedrock host, not in GCP.
Usage: python -m intake.bedrock_pass <batch_id> [--dry-run]
Reads work/intake/<batch>/needs_second_read.jsonl, writes work/intake/<batch>/second_read.jsonl and updates filing records
(decided_by readers_agree | opus_adjudicator). Resumable. Uses AWS profile 'bedrock'; never logs page content."""
import argparse, json, os, sys
from mrdcommon.store import GcsStore
from .parse import parse_classify
from .vendor import classifier_v3 as V3

SONNET = "global.anthropic.claude-sonnet-5-5"
OPUS = "global.anthropic.claude-opus-5-5"
SESSION_NAME = "page-classifier"
REGION = "ap-south-1"


def converse_kwargs(model, system, jpeg):
    """No temperature: Opus 5.5 on Bedrock rejects it."""
    return dict(modelId=model, system=system, inferenceConfig={"maxTokens": 600},
                messages=[{"role": "user", "content": [{"image": {"format": "jpeg", "source": {"bytes": jpeg}}},
                                                        {"text": "Classify this page. Reply with only the JSON object, no other words."}]}])


def _session():
    import boto3, botocore.session
    if os.environ.get("MRD_BEDROCK_AUTH", "profile").lower() == "oidc":   # Cloud Run: GCP service account -> OIDC -> STS, no AWS keys (classifier/aws_federation.py)
        try: from classifier.aws_federation import get_bedrock_session
        except ImportError: from aws_federation import get_bedrock_session
        return get_bedrock_session(session_name=SESSION_NAME)
    bs = botocore.session.get_session()
    bs.set_config_variable("profile", "bedrock")
    try:
        bs.full_config["profiles"]["bedrock"]["role_session_name"] = SESSION_NAME
    except KeyError:
        pass
    return boto3.Session(botocore_session=bs)


def _caller(model, prompt):
    rt = _session().client("bedrock-runtime", region_name=REGION)
    system = [{"text": prompt}, {"cachePoint": {"type": "default"}}]   # catalogue prompt is ~6k tokens: bill it cached

    def call(jpeg):
        r = rt.converse(**converse_kwargs(model, system, jpeg))
        return next(b["text"] for b in r["output"]["message"]["content"] if "text" in b)
    return call


def run(store, batch_id, second, referee=None, codes=None):
    """second/referee: callables jpeg->reply text. Referee is optional (Opus step: only for disagreements)."""
    base = f"work/intake/{batch_id}"
    todo = [json.loads(l) for l in store.get_bytes(f"{base}/needs_second_read.jsonl").decode().splitlines() if l.strip()]
    out_key = f"{base}/second_read.jsonl"
    done = {(r["sha256"], r["page"]): r for r in (json.loads(l) for l in store.get_bytes(out_key).decode().splitlines())} if store.exists(out_key) else {}
    for t in todo:
        k = (t["sha256"], t["page"])
        if k in done:
            continue
        jpeg = store.get_bytes(t["image"])
        s = parse_classify(second(jpeg), codes)["form_code"]
        g = t.get("gemini_form_code")
        if s and g and V3.MERGE.get(s, s) == g:
            code, how = g, "readers_agree"
        elif referee:
            code = parse_classify(referee(jpeg), codes)["form_code"] or s or g
            how = "opus_adjudicator"
        else:
            code, how = (s or g), "single_reader"
        done[k] = {**{x: t[x] for x in ("batch_id", "sha256", "page")}, "form_code": V3.MERGE.get(code, code) if code else None, "decided_by": how, "sonnet": s}
    store.put_bytes(out_key, "".join(json.dumps(r, sort_keys=True) + "\n" for r in done.values()).encode(), "application/x-ndjson")
    refile(store, batch_id, done)
    return len(done)


def refile(store, batch_id, done):
    """Overlay second-read decisions onto pages.jsonl and rebuild this batch's filing records (same doc_ids; originals stay in object history)."""
    from .filing import build_record
    base = f"work/intake/{batch_id}"
    cat = V3.load_catalogue()
    pages = [json.loads(l) for l in store.get_bytes(f"{base}/pages.jsonl").decode().splitlines() if l.strip()]
    for p in pages:
        d = done.get((p["sha256"], p["page"]))
        if d and d["form_code"]:
            p["form_code"], p["decided_by"] = d["form_code"], d["decided_by"]
    store.put_bytes(f"{base}/pages.jsonl", "".join(json.dumps(r, sort_keys=True) + "\n" for r in pages).encode(), "application/x-ndjson")
    for k in store.list(f"filed/records/{batch_id}/"):
        old = store.get_json(k)
        a, b = old["pages"]
        pp = [p for p in pages if p["sha256"] == old["sha256"]][a - 1:b]
        if len(pp) != b - a + 1:
            continue                       # never rebuild a record from missing pages
        new = build_record(batch_id, old["operator"], old["site"], old["sha256"], a, b, pp, cat, old["created_at"])
        store.put_json(k, new)


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("batch_id"); ap.add_argument("--opus-model", default=os.environ.get("OPUS_MODEL", OPUS))
    a = ap.parse_args(argv)
    store = GcsStore(os.environ.get("INBOX_BUCKET", "clinical-infra-mrd-inbox"))
    prompt, codes = V3.catalogue_prompt()
    n = run(store, a.batch_id, _caller(SONNET, prompt), _caller(a.opus_model, prompt) if a.opus_model else None, codes)
    print(f"second reads written: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
