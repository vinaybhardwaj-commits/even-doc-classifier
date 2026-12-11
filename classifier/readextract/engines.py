"""Engine adapters: Bedrock (Anthropic: Sonnet/Opus), Vertex (Gemini Flash), optional Document AI fallback.
Every engine goes through Engine.invoke(): global concurrency limit, budget reservation, retry with backoff,
and a validator so a failed or malformed answer is never returned as a result (it is retried, then raises CallFailed)."""
import time
from dataclasses import dataclass
from .cost import BudgetExceeded, call_cost, EST_PER_IMAGE

BEDROCK_IDS = {"opus": "global.anthropic.claude-opus-5-5", "sonnet": "global.anthropic.claude-sonnet-5-5"}
VERTEX_IDS = {"gflash": "gemini-3.5-flash"}


@dataclass
class CallResult:
    text: str
    in_tok: int
    out_tok: int
    cost_usd: float      # all attempts of this invoke, including failed ones that returned tokens
    latency_s: float
    engine: str
    attempts: int


class CallFailed(Exception):
    def __init__(self, msg, cost_usd=0.0, engine=None):
        super().__init__(msg)
        self.cost_usd = cost_usd
        self.engine = engine


class Engine:
    name = "base"

    def __init__(self, limiter, meter, retries=3, backoff=2.0, sleep=time.sleep):
        self.limiter, self.meter, self.retries, self.backoff, self.sleep = limiter, meter, retries, backoff, sleep

    def _call(self, system, images, user_text):  # -> (text, in_tok, out_tok)
        raise NotImplementedError

    def invoke(self, system, images, user_text="Process this page.", validate=None):
        est = EST_PER_IMAGE[self.name] * max(1, len(images))
        total, err, t0 = 0.0, "no attempt", time.time()
        for k in range(self.retries):
            self.meter.reserve(est)          # raises BudgetExceeded: no retry, propagates
            got = None
            try:
                with self.limiter:
                    got = self._call(system, images, user_text)
            except BudgetExceeded:
                raise
            except Exception as e:
                err = f"{type(e).__name__}: {str(e)[:160]}"
            if got is None:
                self.meter.settle(est, self.name, 0.0)
            else:
                text, i, o = got
                c = call_cost(self.name, i, o)
                self.meter.settle(est, self.name, c)
                total += c
                if text and text.strip() and (validate is None or validate(text)):
                    return CallResult(text, i, o, total, round(time.time() - t0, 2), self.name, k + 1)
                err = "empty or invalid answer"
            if k + 1 < self.retries:
                self.sleep(self.backoff * 2 ** k)
        raise CallFailed(err, total, self.name)


class Bedrock(Engine):
    """Anthropic on Bedrock. System prompt is passed unchanged with cachePoint as the LAST system block; no temperature."""

    def __init__(self, name, limiter, meter, profile="page-classifier", region="ap-south-1", client=None, max_tokens=8000, **kw):
        super().__init__(limiter, meter, **kw)
        self.name, self.model, self.max_tokens, self.profile = name, BEDROCK_IDS[name], max_tokens, profile
        if client is None:
            import boto3
            client = boto3.Session(profile_name=profile).client("bedrock-runtime", region_name=region)
        self.rt = client

    def _call(self, system, images, user_text):
        content = [{"image": {"format": "jpeg", "source": {"bytes": b}}} for b in images] + [{"text": user_text}]
        r = self.rt.converse(modelId=self.model, system=[{"text": system}, {"cachePoint": {"type": "default"}}],
                             inferenceConfig={"maxTokens": self.max_tokens}, messages=[{"role": "user", "content": content}])
        text = "".join(x.get("text", "") for x in r["output"]["message"]["content"])
        u = r.get("usage", {})
        return text, u.get("inputTokens", 0), u.get("outputTokens", 0)


class Gemini(Engine):
    """Gemini 3.5 Flash on Vertex, thinking budget 0."""
    name = "gflash"

    def __init__(self, limiter, meter, location="asia-south1", client=None, max_tokens=8000, **kw):
        super().__init__(limiter, meter, **kw)
        self.model, self.max_tokens = VERTEX_IDS["gflash"], max_tokens
        if client is None:
            from google import genai
            client = genai.Client(vertexai=True, project="clinical-infra", location=location)
        self.c = client

    def _call(self, system, images, user_text):
        from google.genai import types
        parts = [types.Part.from_bytes(data=b, mime_type="image/jpeg") for b in images] + [user_text]
        cfg = types.GenerateContentConfig(temperature=0, system_instruction=system, max_output_tokens=self.max_tokens,
                                          thinking_config=types.ThinkingConfig(thinking_budget=0))
        r = self.c.models.generate_content(model=self.model, contents=parts, config=cfg)
        u = r.usage_metadata
        return r.text or "", getattr(u, "prompt_token_count", 0) or 0, (getattr(u, "candidates_token_count", 0) or 0) + (getattr(u, "thoughts_token_count", 0) or 0)


class DocAIFallback(Engine):
    """Optional last-resort reader (Even prod path). NOT a primary reader (bake-off CER 34.9%). images = [original page bytes]."""
    name = "docai"

    def __init__(self, limiter, meter, ocr=None, **kw):
        super().__init__(limiter, meter, **kw)
        if ocr is None:
            from classifier.ocr.engines import DocAI
            ocr = DocAI()
        self.ocr = ocr

    def _call(self, system, images, user_text):
        text, _, _ = self.ocr.call(images[0], "")
        return text, 0, 0
