"""mrd-medgemma: MedGemma 2 / Gemma 4 vision reader+extractor for EHRC scans on Modal (own app, own volume; reuses the ddi-hf secret read-only).
Weights, data and adapters live on Modal volumes, never in git.
  modal run mrd_medgemma.py::fetch --models e4b,26b,ctl     # cache weights
Inference: ReaderE4B / Reader26B / ReaderFT (any model dir on the volume) .run_batch(items) -> texts + timing."""
import time
import modal

MODELS = {
    "e4b": "google/medgemma-2-E4B-it",
    "26b": "google/medgemma-2-26B-A4B-it",
    "ctl": "google/gemma-4-E4B-it",          # same-size general vision control
    "ctl_q3": "Qwen/Qwen2.5-VL-7B-Instruct",
}
VOL_PATH, DATA_PATH = "/models", "/data"
app = modal.App("mrd-medgemma")
vol = modal.Volume.from_name("mrd-medgemma-weights", create_if_missing=True)
data = modal.Volume.from_name("mrd-medgemma-data", create_if_missing=True)
hf = modal.Secret.from_name("ddi-hf")

base = modal.Image.debian_slim(python_version="3.12").env({"HF_HOME": VOL_PATH, "HF_HUB_ENABLE_HF_TRANSFER": "1"})
infer_image = base.pip_install("vllm", "huggingface_hub[hf_transfer]", "pillow").env({"VLLM_USE_FLASHINFER_SAMPLER": "0"}).add_local_python_source("loopguard")
train_image = base.pip_install("torch", "torchvision", "transformers", "peft", "accelerate", "huggingface_hub[hf_transfer]", "pillow", "bitsandbytes", "safetensors")


@app.function(image=base.pip_install("huggingface_hub[hf_transfer]"), secrets=[hf], volumes={VOL_PATH: vol}, timeout=7200)
def fetch(which: str = "e4b,26b,ctl"):
    import os
    from huggingface_hub import snapshot_download
    tok = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    for k in which.split(","):
        p = snapshot_download(MODELS[k], token=tok)
        print(k, MODELS[k], "->", p, flush=True)
        vol.commit()


def model_path(key: str):
    """key: e4b|26b|ctl|... (HF repo cached in HF_HOME) or 'ft/<dir>' (merged model dir on the weights volume)."""
    if key.startswith("ft/"):
        return f"{VOL_PATH}/{key}"
    from huggingface_hub import snapshot_download
    return snapshot_download(MODELS[key], local_files_only=True)


class _Base:
    @modal.enter()
    def load(self):
        from vllm import LLM
        self.t_load = time.time()
        self.llm = LLM(model=model_path(self.key), max_model_len=self.max_len, gpu_memory_utilization=0.92,
                       limit_mm_per_prompt={"image": 4}, max_num_seqs=48, trust_remote_code=False)
        self.t_load = time.time() - self.t_load

    def _run_batch(self, items: list, max_tokens: int = 6000, temperature: float = 0.0, repetition_penalty: float = 1.0, loop_guard: bool = False, guided_json: dict = None, logprobs: int = 0, runaway_guard: bool = False):
        """items: [{id, system, user, jpegs:[bytes]}] -> {results:[{id,text,in_tok,out_tok,finish}], wall_s, n}"""
        import base64
        from vllm import SamplingParams
        msgs = []
        for it in items:
            content = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(j).decode()}} for j in it["jpegs"]]
            content.append({"type": "text", "text": it.get("user") or "Process this page."})
            m = ([{"role": "system", "content": it["system"]}] if it.get("system") else []) + [{"role": "user", "content": content}]
            msgs.append(m)
        sp = SamplingParams(temperature=temperature, max_tokens=max_tokens, repetition_penalty=repetition_penalty, logprobs=(logprobs or None))
        if guided_json:  # round-7 fix: decode against a JSON schema (form_code enum); vLLM API differs by version
            try:
                from vllm.sampling_params import StructuredOutputsParams
                sp.structured_outputs = StructuredOutputsParams(json=guided_json)
            except ImportError:
                from vllm.sampling_params import GuidedDecodingParams
                sp.guided_decoding = GuidedDecodingParams(json=guided_json)
        t0 = time.time()
        outs = self.llm.chat(msgs, sp, use_tqdm=False)
        res = [{"id": it["id"], "text": o.outputs[0].text, "in_tok": len(o.prompt_token_ids), "out_tok": len(o.outputs[0].token_ids),
                "finish": o.outputs[0].finish_reason, "loop": False, "retried": False} for it, o in zip(items, outs)]
        if logprobs:  # calibration (cycle/calibrate.py): every generated token with its logprob and the top-k alternatives (classification replies are ~40 tokens)
            for r, o in zip(res, outs):
                co = o.outputs[0]; r["tok_lps"] = [[(lp[t].decoded_token if t in lp else None), (lp[t].logprob if t in lp else None), {v.decoded_token: v.logprob for v in lp.values()}] for t, lp in zip(co.token_ids, co.logprobs or [])]
        if loop_guard:
            import loopguard
            bad = [k for k, r in enumerate(res) if loopguard.detect(r["text"], r["finish"])]
            if bad:  # one retry, sampled with a repetition penalty and a tighter token cap; else keep the original with the loop tail trimmed
                sp2 = SamplingParams(temperature=0.5, top_p=0.95, max_tokens=min(max_tokens, 2500), repetition_penalty=1.08)
                outs2 = self.llm.chat([msgs[k] for k in bad], sp2, use_tqdm=False)
                for k, o2 in zip(bad, outs2):
                    r, t2, f2 = res[k], o2.outputs[0].text, o2.outputs[0].finish_reason
                    r["retried"] = True; r["out_tok"] += len(o2.outputs[0].token_ids)
                    if not loopguard.detect(t2, f2): r["text"], r["finish"] = t2, f2
                    else: r["loop"] = True; r["text"] = loopguard.clean(r["text"])
        if runaway_guard:  # reader A: flag (and trim) pages whose output is > 3x the expected length or repeats lines; the caller routes flagged pages to Opus
            import loopguard
            for it, r in zip(items, res):
                why = loopguard.runaway(r["text"], r["finish"], it.get("expected_chars"))
                r["runaway"] = why
                if why: r["text"] = loopguard.clean(r["text"])[: int(3 * (it.get("expected_chars") or loopguard.EXPECTED_CHARS))]
        wall = time.time() - t0
        return {"results": res, "wall_s": wall, "n": len(items), "load_s": self.t_load}


_common = dict(image=infer_image, secrets=[hf], volumes={VOL_PATH: vol}, timeout=3600, scaledown_window=120, max_containers=1)


@app.cls(gpu="L40S", **_common)
class ReaderL40S(_Base):
    key: str = modal.parameter(default="e4b")
    max_len: int = modal.parameter(default=16384)

    @modal.method()
    def run_batch(self, items: list, max_tokens: int = 6000, temperature: float = 0.0, repetition_penalty: float = 1.0, loop_guard: bool = False, guided_json: dict = None, logprobs: int = 0, runaway_guard: bool = False):
        return self._run_batch(items, max_tokens, temperature, repetition_penalty, loop_guard, guided_json, logprobs, runaway_guard)


@app.cls(gpu="A10G", **_common)
class ReaderA10G(_Base):
    key: str = modal.parameter(default="e4b")
    max_len: int = modal.parameter(default=16384)

    @modal.method()
    def run_batch(self, items: list, max_tokens: int = 6000, temperature: float = 0.0, repetition_penalty: float = 1.0, loop_guard: bool = False, guided_json: dict = None, logprobs: int = 0, runaway_guard: bool = False):
        return self._run_batch(items, max_tokens, temperature, repetition_penalty, loop_guard, guided_json, logprobs, runaway_guard)


@app.cls(gpu="A100-80GB", **_common)
class ReaderA100(_Base):
    key: str = modal.parameter(default="e4b")
    max_len: int = modal.parameter(default=16384)

    @modal.method()
    def run_batch(self, items: list, max_tokens: int = 6000, temperature: float = 0.0, repetition_penalty: float = 1.0, loop_guard: bool = False, guided_json: dict = None, logprobs: int = 0, runaway_guard: bool = False):
        return self._run_batch(items, max_tokens, temperature, repetition_penalty, loop_guard, guided_json, logprobs, runaway_guard)


def _infer(self, system, user, jpegs, max_tokens):
    items = [dict(id=str(k), system=system[k], user=user[k], jpegs=jpegs[k]) for k in range(len(system))]
    r = self._run_batch(items, max_tokens=max(max_tokens), loop_guard=True, repetition_penalty=float(__import__('os').environ.get('MG_REP', '1.0')))
    return [{k: x[k] for k in ("text", "in_tok", "out_tok", "finish")} for x in r["results"]]


# Production entry for the readextract router (engine "medgemma-ft"): one page/document per call, Modal batches concurrent callers server-side.
# Modal forbids a batched method next to other methods, hence separate Engine* classes.
@app.cls(gpu="A100-80GB", **_common)
class EngineA100(_Base):
    key: str = modal.parameter(default="ft/e4b-v1")
    max_len: int = modal.parameter(default=16384)

    @modal.batched(max_batch_size=32, wait_ms=400)
    def infer(self, system: list, user: list, jpegs: list, max_tokens: list) -> list:
        return _infer(self, system, user, jpegs, max_tokens)

@app.cls(gpu="L40S", **_common)
class EngineL40S(_Base):
    key: str = modal.parameter(default="ft/e4b-v1")
    max_len: int = modal.parameter(default=16384)

    @modal.batched(max_batch_size=32, wait_ms=400)
    def infer(self, system: list, user: list, jpegs: list, max_tokens: list) -> list:
        return _infer(self, system, user, jpegs, max_tokens)


READERS = {"L40S": ReaderL40S, "A10G": ReaderA10G, "A100": ReaderA100}
GPU_USD_HR = {"L4": 0.80, "A10G": 1.10, "L40S": 1.95, "A100": 2.50, "H100": 3.95}  # Modal list, verify on the billing page
