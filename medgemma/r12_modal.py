"""R12 addendum: dots.mocr (and any r11 model) on kn100 + kn-own-holdout, copied from r11_modal.py (own app mrd-r12-dots; reads weights from volume mrd-r11-weights).
  modal run medgemma/r12_modal.py --name dotsmocr
Original docstring: R11 Step A on Modal: inference-only bake-off of open-weight readers (vLLM). Own app + own weights volume (delete the volume after the round).
  modal run medgemma/r11_modal.py --name qwen35-27b          # reads ~/rcr/r11/sample.json + img/, writes ~/rcr/r11/out/<name>.jsonl and logs gpu seconds in ~/rcr/r11/runs.jsonl
Page images go only to this Modal workspace."""
import os, json, time, io, base64
import modal
VOL = "/models"; app = modal.App("mrd-r12-dots")
vol = modal.Volume.from_name("mrd-r11-weights", create_if_missing=True); hf = modal.Secret.from_name("ddi-hf")
img = (modal.Image.debian_slim(python_version="3.12").env({"HF_HOME": VOL, "HF_HUB_ENABLE_HF_TRANSFER": "1"})
       .pip_install("vllm", "huggingface_hub[hf_transfer]", "pillow", "qwen-vl-utils"))
img_cuda = (modal.Image.from_registry("nvidia/cuda:12.8.1-devel-ubuntu22.04", add_python="3.12").env({"HF_HOME": VOL, "HF_HUB_ENABLE_HF_TRANSFER": "1", "CUDA_HOME": "/usr/local/cuda"})
       .pip_install("vllm", "huggingface_hub[hf_transfer]", "pillow"))  # TP>1 MoE kernels JIT-compile with nvcc
GENERIC = ("You are a document OCR engine for scanned hospital records (English, Kannada, Hindi; printed and handwritten). Transcribe ALL text on the page exactly as written, in natural reading order, top to bottom. "
           "Keep Kannada/Hindi in their own script. Tables: one line per row, cells separated by ' | '. Handwriting: transcribe as best you can; use [illegible] for unreadable words. Do not summarise, correct or add commentary. Output only the transcription.")
# name -> (hf repo, gpu string, tensor_parallel, prompt, usd/hour for the whole container, extra LLM kwargs)
M = {
 "qwen35-27b":   ("Qwen/Qwen3.5-27B", "H100", 1, GENERIC, 3.95, {}),
 "qwen36-35b":   ("Qwen/Qwen3.6-35B-A3B-FP8", "H100", 1, GENERIC, 3.95, {}),
 "qwen35-122b":  ("Qwen/Qwen3.5-122B-A10B-FP8", "H100:2", 2, GENERIC, 7.9, {}),
 "qwen35-397b":  ("Qwen/Qwen3.5-397B-A17B-FP8", "H200:4", 4, GENERIC, 18.2, {}),
 "chandra2":     ("datalab-to/chandra-ocr-2", "H100", 1, "OCR this image to HTML.", 3.95, {}),
 "dotsmocr":     ("dots-studio/dots.mocr", "H100", 1, "Extract the text content from this image.", 3.95, {"trust_remote_code": True}),
 "paddlevl16":   ("PaddlePaddle/PaddleOCR-VL-1.6", "A100-80GB", 1, "OCR:", 2.5, {}),
 "medgemma-r7":  ("ft/26b-r7", "A100-80GB", 1, GENERIC, 2.5, {}),  # merged dir on the existing mrd-medgemma-weights volume, mounted below
}
mg = modal.Volume.from_name("mrd-medgemma-weights")

def _run(name, items, tiled):
    import re
    from vllm import LLM, SamplingParams
    repo, gpu, tp, prompt, usd, kw = M[name]
    path = f"/mg/{repo}" if repo.startswith("ft/") else None
    t0 = time.time()
    if path is None:
        from huggingface_hub import snapshot_download
        path = snapshot_download(repo, token=os.environ.get("HF_TOKEN")); vol.commit()
    t_dl = time.time() - t0; t0 = time.time()
    llm = LLM(model=path, tensor_parallel_size=tp, max_model_len=16384, gpu_memory_utilization=0.92, limit_mm_per_prompt={"image": 1}, max_num_seqs=32, **kw)
    t_load = time.time() - t0
    msgs = []
    for it in items:
        c = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(j).decode()}} for j in it["jpegs"]] if False else None
        msgs.append([{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(it["jpeg"]).decode()}}, {"type": "text", "text": prompt}]}])
    sp = SamplingParams(temperature=0.0, max_tokens=5000, repetition_penalty=1.05)
    t0 = time.time()
    try: outs = llm.chat(msgs, sp, use_tqdm=False, chat_template_kwargs={"enable_thinking": False})
    except TypeError: outs = llm.chat(msgs, sp, use_tqdm=False)
    wall = time.time() - t0
    res = [dict(id=it["id"], text=o.outputs[0].text, in_tok=len(o.prompt_token_ids), out_tok=len(o.outputs[0].token_ids), finish=o.outputs[0].finish_reason) for it, o in zip(items, outs)]
    return dict(results=res, wall_s=wall, load_s=t_load, dl_s=t_dl, n=len(items), usd_hr=usd)

def _mk(name):
    repo, gpu, tp, prompt, usd, kw = M[name]
    def f(items, tiled=False): return _run(name, items, tiled)
    f.__name__ = f.__qualname__ = 'bake_' + name.replace('-', '_')
    globals()[f.__name__] = f
    return app.function(image=(img_cuda if tp > 1 else img), gpu=gpu, secrets=[hf], volumes={VOL: vol, "/mg": mg}, timeout=7200)(f)
FN = {n: _mk(n) for n in M}

@app.local_entrypoint()
def main(name: str = "dotsmocr"):
    from PIL import Image
    O = os.path.expanduser("~/rcr"); items, tag = [], {}
    for d in ("kn100", "kn_own_holdout"):
        for i in json.load(open(f"{O}/{d}/reference.json")):
            p = f"{O}/{d}/pages/{i}.png"
            if os.path.exists(p) and i not in tag:
                im = Image.open(p).convert("RGB"); im.thumbnail((2000, 2000)); b = io.BytesIO(); im.save(b, "JPEG", quality=88); items.append(dict(id=i, jpeg=b.getvalue())); tag[i] = d
    r = FN[name].remote(items)
    with open(f"{O}/r12/dots_{name}.jsonl", "w") as f:
        for x in r["results"]: f.write(json.dumps(dict(x, set=tag[x["id"]]), ensure_ascii=False) + "\n")
    print({k: r[k] for k in ("wall_s", "load_s", "dl_s", "n", "usd_hr")}, "pages/h", round(r["n"] / r["wall_s"] * 3600))
