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
        try: from classifier.aws_federation import session as _bsess
        except ImportError: from aws_federation import session as _bsess
        client = _bsess(profile_name=profile).client("bedrock-runtime", region_name=region)
    system = [{"text": SYSTEM_PROMPT}, {"cachePoint": {"type": "default"}}]

    def adjudicate(evidence, candidates):
        user = json.dumps({"document": evidence, "candidates": candidates[:3]}, sort_keys=True, ensure_ascii=False)
        r = client.converse(modelId=model_id, system=system, messages=[{"role": "user", "content": [{"text": user}]}],
                            inferenceConfig={"maxTokens": MAX_TOKENS})
        text = next((x["text"] for x in r["output"]["message"]["content"] if "text" in x), "")
        return parse_reply(text)
    return adjudicate


# ---------------- page-image adjudicator (the 11 Dec run's prompt) ----------------
SYS_ADJ = ("You decide whether the patient in scanned Indian hospital record pages is the same person as one of the candidate registry patients listed. "
 "Use the printed or handwritten patient identity on the pages (name, age, sex, UHID, dates). Ignore relative, attender, guardian or doctor names. "
 "A baby page ('Baby of', 'B/O') is not an adult. Table-confusable digits (0/6/8/9, 1/7, 5/6, 3/8) can be misread; do not rely on a number alone when name, age or sex disagree. "
 "Answer same only when the pages clearly show this candidate's person; different when they clearly show someone else; cannot_tell otherwise. Choose at most one candidate. "
 "Reply with JSON only: {\"decision\":\"same|different|cannot_tell\",\"candidate_uhid\":\"UHID of the chosen candidate or empty\",\"reason\":\"under 25 words, no personal names\"}.")


def cand_text(candidates, doc_dates=()):
    """Candidate block of the user message. candidates: pack['candidates'] dicts (uhid, names, gender, age_raw, visits)."""
    import datetime as dt
    ds = []
    for d in doc_dates:
        try: ds.append(dt.date.fromisoformat(str(d)[:10]))
        except ValueError: pass
    def vis(c):
        L = []
        for v in c.get("visits") or []:
            try: a = dt.date.fromisoformat(v["start"]) if v.get("start") else None
            except ValueError: a = None
            if a: L.append((a, v.get("end") or v["start"]))
        L = sorted(set(L), key=lambda x: min(abs((x[0] - d).days) for d in ds) if ds else 0)[:4]
        return "; ".join(f"{a}..{b}" for a, b in L) or "none on record"
    lines = [f"Candidate {i + 1}: UHID {c['uhid']}; name {(c.get('names') or [''])[0]}; sex {c.get('gender_raw') or c.get('gender', '')}; age {c.get('age_raw') or c.get('age') or ''}; Even admissions/visits: {vis(c)}"
             for i, c in enumerate(candidates)]
    return "\n".join(lines) + "\nDo the pages show the same person as one of these candidates? JSON only."


def cache_usable(c, asked):
    """A cached answer may be reused only for the candidate set it was given for. Entries that do not record their candidates
    are never reused. A 'same X' answer also stands for a SUBSET of the original set that still holds X (fewer alternatives)."""
    if c is None or not c.get("cands"): return False
    given, asked = set(c["cands"]), set(asked)
    if given == asked: return True
    return c.get("decision") == "same" and c.get("candidate_uhid") in asked and asked <= given


def valid_page_reply(j): return isinstance(j, dict) and j.get("decision") in ("same", "different", "cannot_tell")


def _to_verdict(j):
    return {"verdict": j["decision"], "candidate": str(j.get("candidate_uhid") or ""), "reason": str(j.get("reason") or "")[:300]}


def make_page_adjudicator(images, meter, cache=None, client=None, profile=DEFAULT_PROFILE, region=DEFAULT_REGION, model_id=MODEL_ID, offline=False):
    """R4 with page images. -> callable(evidence, candidates, ctx) -> {verdict, candidate, reason}. Answers are cached per file
    (sha256) with the candidate UHIDs they were asked about; offline=True never calls the model (cache miss -> cannot_tell)."""
    from . import models as MD
    from .stagecache import StageCache
    cache = cache if cache is not None else StageCache(None)
    holder = {"c": client}

    def adjudicate(evidence, candidates, ctx=None):
        sha = (ctx or {}).get("sha256") or (ctx or {}).get("file")
        c = cache.get(sha)
        if not cache_usable(c, [x["uhid"] for x in candidates]):
            if offline: return {"verdict": "cannot_tell", "candidate": "", "reason": "no cached answer"}
            imgs = images(sha, 6)
            if not imgs: return {"verdict": "cannot_tell", "candidate": "", "reason": "no page images"}
            if holder["c"] is None: holder["c"] = MD.bedrock_client(profile, region)
            j = MD.call_bedrock(holder["c"], "opus", model_id, SYS_ADJ, imgs, cand_text(candidates, evidence.get("document_dates", ())), meter)
            if not valid_page_reply(j): raise ValueError("bad adjudicator reply")
            c = {"decision": j["decision"], "candidate_uhid": j.get("candidate_uhid") or "", "reason": j.get("reason") or "", "cands": [x["uhid"] for x in candidates]}
            cache.put(sha, c)
        return _to_verdict(c)
    adjudicate.wants_ctx = True
    return adjudicate
