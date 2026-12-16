"""Engine adapters: Bedrock (Anthropic: Sonnet/Opus), Vertex (Gemini Flash), optional Document AI fallback.
Every engine goes through Engine.invoke(): global concurrency limit, budget reservation, retry with backoff,
and a validator so a failed or malformed answer is never returned as a result (it is retried, then raises CallFailed)."""
import time
from dataclasses import dataclass
from .cost import BudgetExceeded, call_cost, typical_cost, worst_case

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
    def __init__(self, msg, cost_usd=0.0, engine=None, truncated=False):
        super().__init__(msg)
        self.truncated = truncated
        self.cost_usd = cost_usd
        self.engine = engine


class Engine:
    name = "base"

    def __init__(self, limiter, meter, retries=3, backoff=2.0, sleep=time.sleep):
        self.limiter, self.meter, self.retries, self.backoff, self.sleep = limiter, meter, retries, backoff, sleep

    max_tokens = 8000

    def _call(self, system, images, user_text, max_tokens):  # -> (text, in_tok, out_tok) or (text, in_tok, out_tok, truncated)
        raise NotImplementedError

    def invoke(self, system, images, user_text="Process this page.", validate=None, max_tokens=None):
        mt = max_tokens or self.max_tokens
        worst, typ = worst_case(self.name, len(images), mt), typical_cost(self.name, len(images))
        total, err, t0 = 0.0, "no attempt", time.time()
        for k in range(self.retries):
            self.meter.reserve(worst)        # raises BudgetExceeded: no retry, propagates
            got = None
            try:
                with self.limiter:
                    got = self._call(system, images, user_text, mt)
            except BudgetExceeded:
                raise
            except Exception as e:
                err = f"{type(e).__name__}: {str(e)[:160]}"
            if got is None:
                # the call may have been billed before it failed (timeout after send): meter it at the typical cost, never at 0
                self.meter.settle(worst, self.name, typ)
                total += typ
            else:
                text, i, o = got[:3]
                c = call_cost(self.name, i, o)
                self.meter.settle(worst, self.name, c)
                total += c
                if len(got) > 3 and got[3]:   # stopped at max_tokens: output is cut off, and an identical retry would be too
                    raise CallFailed("truncated at max_tokens", total, self.name, truncated=True)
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
            try: from classifier.aws_federation import session as _bsess
            except ImportError: from aws_federation import session as _bsess
            from botocore.config import Config
            # our own retry loop does the retrying (and the metering); botocore must not silently re-bill, and long outputs need a long read timeout
            cfg = Config(retries={"max_attempts": 1, "mode": "standard"}, read_timeout=300, connect_timeout=10)
            client = _bsess(profile_name=profile).client("bedrock-runtime", region_name=region, config=cfg)
        self.rt = client

    def _call(self, system, images, user_text, max_tokens):
        content = [{"image": {"format": "jpeg", "source": {"bytes": b}}} for b in images] + [{"text": user_text}]
        r = self.rt.converse(modelId=self.model, system=[{"text": system}, {"cachePoint": {"type": "default"}}],
                             inferenceConfig={"maxTokens": max_tokens}, messages=[{"role": "user", "content": content}])
        text = "".join(x.get("text", "") for x in r["output"]["message"]["content"])
        u = r.get("usage", {})
        return text, u.get("inputTokens", 0), u.get("outputTokens", 0), r.get("stopReason") == "max_tokens"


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

    def _call(self, system, images, user_text, max_tokens):
        from google.genai import types
        parts = [types.Part.from_bytes(data=b, mime_type="image/jpeg") for b in images] + [user_text]
        cfg = types.GenerateContentConfig(temperature=0, system_instruction=system, max_output_tokens=max_tokens,
                                          thinking_config=types.ThinkingConfig(thinking_budget=0))
        r = self.c.models.generate_content(model=self.model, contents=parts, config=cfg)
        u = r.usage_metadata
        cands = getattr(r, "candidates", None) or []
        trunc = bool(cands) and "MAX_TOKENS" in str(getattr(cands[0], "finish_reason", ""))
        return r.text or "", getattr(u, "prompt_token_count", 0) or 0, (getattr(u, "candidates_token_count", 0) or 0) + (getattr(u, "thoughts_token_count", 0) or 0), trunc


class MedGemmaFT(Engine):
    """Fine-tuned MedGemma on Modal (app mrd-medgemma, own volume). Engine name "medgemma-ft"; same contract and output schema as the other
    engines (the same system prompts go in, the same JSON/transcription comes out), so the router and pipeline need no changes. Patient pages go to Modal only
    (approved by Dr Bhardwaj). Modal batches concurrent callers server-side (@modal.batched)."""
    name = "medgemma-ft"

    def __init__(self, limiter, meter, key="ft/e4b-v1", gpu="A100", app="mrd-medgemma", client=None, max_tokens=8000, **kw):
        super().__init__(limiter, meter, **kw)
        self.key, self.max_tokens = key, max_tokens
        if client is None:
            import modal
            client = modal.Cls.from_name(app, {"L40S": "EngineL40S", "A100": "EngineA100"}[gpu])(key=key)
        self.c = client

    def _call(self, system, images, user_text, max_tokens):
        r = self.c.infer.remote(system, user_text, list(images), max_tokens)
        return r["text"], r["in_tok"], r["out_tok"], r["finish"] == "length"


class DocAIFallback(Engine):
    """Optional last-resort reader (Even prod path). NOT a primary reader (bake-off CER 34.9%). images = [original page bytes]."""
    name = "docai"

    def __init__(self, limiter, meter, ocr=None, **kw):
        super().__init__(limiter, meter, **kw)
        if ocr is None:
            from classifier.ocr.engines import DocAI
            ocr = DocAI()
        self.ocr = ocr

    def _call(self, system, images, user_text, max_tokens):
        text, _, _ = self.ocr.call(images[0], "")
        return text, 0, 0
