"""Model calls for the R3 / R4 / R5 hooks, with the cost rules: the system prompt is a module constant sent byte-identical
(cachePoint is the LAST system block), no temperature, retry with backoff, every call metered against the USD cap.
Bedrock default profile is 'page-classifier'; Gemini runs on Vertex with thinking budget 0."""
import json, random, re, time
from .meter import CapReached

DEFAULT_PROFILE, DEFAULT_REGION = "page-classifier", "ap-south-1"
M_SONNET, M_OPUS = "global.anthropic.claude-sonnet-5-5", "global.anthropic.claude-opus-5-5"
M_GEMINI = "gemini-3.5-flash"


def parse_json(t):
    m = re.search(r"\{.*\}", t or "", re.S)
    if not m: raise ValueError("no json")
    return json.loads(m.group(0))


def retry(fn, meter=None, tries=5, sleep=time.sleep, kind=None):
    last = None
    for k in range(tries):
        if meter: meter.check(kind)
        try: return fn()
        except CapReached: raise
        except Exception as e:
            last = e; sleep(min(60, 2 ** (k + 1)) + random.random())
    raise last


def bedrock_client(profile=DEFAULT_PROFILE, region=DEFAULT_REGION):
    import boto3
    try: from classifier.aws_federation import session as _bsess
    except ImportError: from aws_federation import session as _bsess
    from botocore.config import Config
    return _bsess(profile_name=profile).client("bedrock-runtime", region_name=region,
                                                      config=Config(max_pool_connections=40, retries={"max_attempts": 1}, read_timeout=180))


def call_bedrock(client, kind, model, system, images, text, meter, max_tokens=3000, sleep=time.sleep):
    """images: list of JPEG bytes. -> parsed JSON dict."""
    def go():
        r = client.converse(modelId=model, system=[{"text": system}, {"cachePoint": {"type": "default"}}],
                            messages=[{"role": "user", "content": [{"image": {"format": "jpeg", "source": {"bytes": b}}} for b in images] + [{"text": text}]}],
                            inferenceConfig={"maxTokens": max_tokens}, additionalModelRequestFields={"output_config": {"effort": "low"}})
        u = r.get("usage", {})
        if meter: meter.add(kind, u.get("inputTokens", 0), u.get("outputTokens", 0), u.get("cacheReadInputTokens", 0), u.get("cacheWriteInputTokens", 0))
        return parse_json(next((x["text"] for x in r["output"]["message"]["content"] if "text" in x), ""))
    return retry(go, meter, sleep=sleep, kind=kind)


def gemini_client(project="clinical-infra", location="asia-south1"):
    from google import genai
    from google.genai import types
    return genai.Client(vertexai=True, project=project, location=location, http_options=types.HttpOptions(timeout=120_000))


def call_gemini(client, system, images, text, meter, model=M_GEMINI, sleep=time.sleep):
    def go():
        from google.genai import types
        r = client.models.generate_content(model=model, contents=[types.Part.from_bytes(data=b, mime_type="image/jpeg") for b in images] + [text],
            config=types.GenerateContentConfig(system_instruction=system, response_mime_type="application/json", max_output_tokens=1500,
                                               thinking_config=types.ThinkingConfig(thinking_budget=0)))
        um = r.usage_metadata
        if meter: meter.add("gem", um.prompt_token_count or 0, um.candidates_token_count or 0)
        j, _ = json.JSONDecoder().raw_decode(r.text.strip())
        return j[0] if isinstance(j, list) else j
    return retry(go, meter, sleep=sleep, kind="gem")
