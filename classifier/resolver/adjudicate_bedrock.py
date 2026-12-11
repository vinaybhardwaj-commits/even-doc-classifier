"""R4 adjudicator on Bedrock (Claude Opus via Converse). Cost rules: the system prompt is a module constant sent
byte-identical on every call, cachePoint is the LAST system block, NO temperature parameter (Anthropic models reject it),
AWS profile name is passed in (default 'page-classifier'). Not exercised in tests except with an injected fake client."""
import json, re

MODEL_ID = "global.anthropic.claude-opus-5-5"
DEFAULT_PROFILE = "page-classifier"
DEFAULT_REGION = "ap-south-1"
MAX_TOKENS = 600

SYSTEM_PROMPT = (
    "You decide whether a scanned hospital document belongs to one registered patient. You receive the identity "
    "fields read from the document pages (UHID, name, IP number, age/sex, hospital, dates; OCR may misread digits "
    "0/6/8/9, 1/7, 5/6, 3/8, 2/7) and up to three candidate registry rows with their visits. Rules: a name carrying a "
    "relationship marker (B/O, W/O, S/O, D/O, C/O, baby of) is NOT the adult named after the marker; a baby's document "
    "never belongs to the mother. Folder or batch names are not evidence. Names may differ by honorific, initials, "
    "transliteration, vowel or double-letter drift and token order. If the evidence does not clearly single out one "
    "candidate, answer cannot_tell. A wrong link is far worse than no link. Answer with JSON only: "
    "{\"verdict\": \"same|different|cannot_tell\", \"candidate\": \"<the chosen candidate's id field, or empty>\", \"reason\": \"<one sentence, no names>\"}."
)


def parse_reply(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m: return {"verdict": "cannot_tell", "candidate": "", "reason": "no json in reply"}
    try: j = json.loads(m.group(0))
    except ValueError: return {"verdict": "cannot_tell", "candidate": "", "reason": "bad json in reply"}
    v = str(j.get("verdict", "")).lower()
    return {"verdict": v if v in ("same", "different", "cannot_tell") else "cannot_tell",
            "candidate": str(j.get("candidate") or ""), "reason": str(j.get("reason") or "")[:300]}


def make_adjudicator(profile=DEFAULT_PROFILE, region=DEFAULT_REGION, model_id=MODEL_ID, client=None):
    """-> callable(evidence: dict, candidates: list[dict]) -> {verdict, candidate, reason}. `client` is injectable for tests."""
    if client is None:
        import boto3
        client = boto3.Session(profile_name=profile).client("bedrock-runtime", region_name=region)
    system = [{"text": SYSTEM_PROMPT}, {"cachePoint": {"type": "default"}}]

    def adjudicate(evidence, candidates):
        user = json.dumps({"document": evidence, "candidates": candidates[:3]}, sort_keys=True, ensure_ascii=False)
        r = client.converse(modelId=model_id, system=system, messages=[{"role": "user", "content": [{"text": user}]}],
                            inferenceConfig={"maxTokens": MAX_TOKENS})
        text = next((x["text"] for x in r["output"]["message"]["content"] if "text" in x), "")
        return parse_reply(text)
    return adjudicate
