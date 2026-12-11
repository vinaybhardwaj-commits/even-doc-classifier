"""R5 cross-family confirmer (Gemini on Vertex). Same contract as the R4 adjudicator; an R4-only link files only if
this agrees on the same candidate. Not exercised in tests except with an injected fake client."""
import json
from .adjudicate_bedrock import SYSTEM_PROMPT, parse_reply

MODEL = "gemini-3.5-flash"


def make_confirmer(project="clinical-infra", location="asia-south1", model=MODEL, client=None):
    types = None
    if client is None:
        from google import genai
        from google.genai import types
        client = genai.Client(vertexai=True, project=project, location=location, http_options=types.HttpOptions(timeout=90_000))
    else:
        try:
            from google.genai import types
        except Exception: types = None

    def confirm(evidence, candidates):
        user = json.dumps({"document": evidence, "candidates": candidates[:3]}, sort_keys=True, ensure_ascii=False)
        cfg = types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT, temperature=0, max_output_tokens=600) if types else {}
        r = client.models.generate_content(model=model, contents=[user], config=cfg)
        return parse_reply(r.text)
    return confirm


def make_page_confirmer(images, meter, cache=None, client=None, project="clinical-infra", location="asia-south1", model=MODEL, offline=False):
    """R5 with page images (same prompt and candidate block as R4, Gemini thinking 0). Contract as make_page_adjudicator."""
    from . import models as MD
    from .adjudicate_bedrock import SYS_ADJ, cand_text, valid_page_reply, _to_verdict
    from .stagecache import StageCache
    cache = cache if cache is not None else StageCache(None)
    holder = {"c": client}

    def confirm(evidence, candidates, ctx=None):
        sha = (ctx or {}).get("sha256") or (ctx or {}).get("file")
        c = cache.get(sha)
        if c is None or (not offline and c.get("cands") and c["cands"] != [x["uhid"] for x in candidates]):
            if offline: return {"verdict": "cannot_tell", "candidate": "", "reason": "no cached answer"}
            imgs = images(sha, 6)
            if not imgs: return {"verdict": "cannot_tell", "candidate": "", "reason": "no page images"}
            if holder["c"] is None: holder["c"] = MD.gemini_client(project, location)
            j = MD.call_gemini(holder["c"], SYS_ADJ, imgs, cand_text(candidates, evidence.get("document_dates", ())), meter, model=model)
            if not valid_page_reply(j): raise ValueError("bad confirmer reply")
            c = {"decision": j["decision"], "candidate_uhid": j.get("candidate_uhid") or "", "reason": j.get("reason") or "", "cands": [x["uhid"] for x in candidates]}
            cache.put(sha, c)
        return _to_verdict(c)
    confirm.wants_ctx = True
    return confirm
