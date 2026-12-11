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
