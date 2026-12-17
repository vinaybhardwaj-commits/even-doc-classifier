"""LoRA fine-tune of a Gemma-family vision-language model on the teacher set, then merge to a servable dir on the weights volume.
Data (PHI, Modal volume only): /data/<set>/train.jsonl + imgs/ (uploaded with `modal volume put mrd-medgemma-data`).
  modal run medgemma/train_lora.py::train --key e4b --out ft/e4b-v1 [--epochs 2] [--gpu a100]
Own app `mrd-medgemma-train`; never touches other apps."""
import time
import modal

VOL_PATH, DATA_PATH = "/models", "/data"
MODELS = {"e4b": "google/medgemma-2-E4B-it", "26b": "google/medgemma-2-26B-A4B-it", "ctl": "google/gemma-4-E4B-it"}
import os
app = modal.App(os.environ.get("MRD_TRAIN_APP", "mrd-medgemma-train"))   # reader B deploys its own copy (mrd-readerb-train) so the live round-training app is untouched
vol = modal.Volume.from_name("mrd-medgemma-weights", create_if_missing=True)
data = modal.Volume.from_name("mrd-medgemma-data", create_if_missing=True)
image = (modal.Image.debian_slim(python_version="3.12").env({"HF_HOME": VOL_PATH, "HF_HUB_ENABLE_HF_TRANSFER": "1", "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"})
         .pip_install("torch", "torchvision", "transformers", "peft", "accelerate", "huggingface_hub[hf_transfer]", "pillow", "safetensors"))
# no HF secret: weights are read from our own volume (local_files_only), so the DDI program's ddi-hf secret is not used (MODAL IS SHARED rule 1, 16 Dec)


def _train(key, out, setname, epochs, lr, rank, max_len, grad_accum, limit, ckpt=True, print_every=5, save=True, init="", skip=0, resume=False, vision=False):
    import json, os, random, math, torch
    from PIL import Image
    from huggingface_hub import snapshot_download
    from transformers import AutoModelForImageTextToText, AutoProcessor
    from peft import LoraConfig, get_peft_model
    path = f"{VOL_PATH}/{key}" if key.startswith("ft/") else snapshot_download(MODELS[key], local_files_only=True)   # reader B: key 'ft/26b-r7' = the merged r7 dir is the base, a fresh LoRA goes on top
    proc = AutoProcessor.from_pretrained(path)
    model = AutoModelForImageTextToText.from_pretrained(path, torch_dtype=torch.bfloat16, device_map={"": 0})
    model.config.use_cache = False
    targets = r".*language_model.*\.(q_proj|k_proj|v_proj|o_proj|gate_proj|up_proj|down_proj)"
    if vision:   # reader B: also the vision encoder attention/MLP (clippable linears wrap an nn.Linear called `linear`) and the multimodal projector
        targets = r"(" + targets + r"|.*vision_tower.*\.(q_proj|k_proj|v_proj|o_proj|gate_proj|up_proj|down_proj)\.linear|.*embed_vision\.embedding_projection)"
    model = get_peft_model(model, LoraConfig(r=rank, lora_alpha=2 * rank, lora_dropout=0.05, target_modules=targets, task_type="CAUSAL_LM"))
    if init:  # continue from an earlier adapter (round N+1)
        from peft import set_peft_model_state_dict
        from safetensors.torch import load_file
        res = set_peft_model_state_dict(model, load_file(f"{VOL_PATH}/adapters/{init}/adapter_model.safetensors")); print('init adapter', init, 'unexpected', len(getattr(res, 'unexpected_keys', []) or []), flush=True)
    model.print_trainable_parameters(); n_tr = sum(p.numel() for p in model.parameters() if p.requires_grad); n_vis = sum(p.numel() for n, p in model.named_parameters() if p.requires_grad and ("vision_tower" in n or "embed_vision" in n)); print("trainable", n_tr, "of which vision+projector", n_vis, flush=True)
    if ckpt: model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False}); model.enable_input_require_grads()
    rows = [json.loads(l) for l in open(f"{DATA_PATH}/{setname}/train.jsonl")]
    random.Random(1).shuffle(rows)
    rows = rows[:limit] if limit else rows

    seg_bad = [0]
    def encode(r):
        img = Image.open(f"{DATA_PATH}/{setname}/imgs/{r['image']}").convert("RGB")
        msgs = [{"role": "system", "content": [{"type": "text", "text": r["system"]}]},
                {"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": r["user"]}]}]
        full = msgs + [{"role": "assistant", "content": [{"type": "text", "text": r["target"]}]}]
        p = proc.apply_chat_template(msgs, add_generation_prompt=True, tokenize=True, return_dict=True, return_tensors="pt")
        f = proc.apply_chat_template(full, add_generation_prompt=False, tokenize=True, return_dict=True, return_tensors="pt")
        n = p["input_ids"].shape[1]
        labels = f["input_ids"].clone(); labels[:, :n] = -100
        if r.get("segments"):   # multi-task page JSON: mask spans whose label is missing (value placeholders), train the rest
            mask = []   # per-character loss weight: 0 = masked (label missing), 1 = normal, >1 = emphasised (round 6: transcription x3)
            for t, tr in r["segments"]: mask += [float(tr)] * len(t)
            wt = torch.zeros(labels.shape, dtype=torch.float32)
            tok = proc.tokenizer(r["target"], add_special_tokens=False, return_offsets_mapping=True)
            tid = tok["input_ids"]; fid = f["input_ids"][0].tolist(); idx = None
            for c in range(max(0, n - 12), n + 3):   # generation prompt can be longer than the real answer start (template adds extra tokens)
                if fid[c:c + len(tid)] == tid: idx = c; break
            if idx is not None:
                labels[0, :idx] = -100; labels[0, idx:n] = f["input_ids"][0, idx:n]
                for j, (a, b) in enumerate(tok["offset_mapping"]):
                    w = mask[min(a, len(mask) - 1)]
                    if not w: labels[0, idx + j] = -100
                    else: wt[0, idx + j] = w
                if bool((wt > 1).any()): f["token_weights"] = wt
            else: seg_bad[0] += 1
        f["labels"] = labels
        return f

    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=lr, weight_decay=0.0)
    step0 = 0
    if resume:   # exact resume (round 6): optimizer state, step count and rows consumed come from the checkpoint written next to the init adapter
        st = torch.load(f"{VOL_PATH}/adapters/{init}/opt.pt", map_location="cuda"); opt.load_state_dict(st["opt"]); step0 = st["step"]; skip = st["consumed"]
        print("resume from", init, "step", step0, "rows consumed", skip, flush=True)
    if skip:  # resume: same shuffle as the interrupted run, drop the rows it already trained on
        random.Random(0).shuffle(rows); rows = rows[skip:]
    total = math.ceil(len(rows) * epochs / grad_accum) + step0; step = step0
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / 10) * 0.5 * (1 + math.cos(math.pi * min(1.0, s / max(1, total)))))
    for _ in range(step0): sched.step()   # advance the cosine schedule to where the interrupted run stopped
    ck_state = [ckpt]
    model.train(); t0 = time.time(); wcount = 0; seen = 0; tok = 0; run_loss = 0.0; run_n = 0; skipped = 0; nan_skips = 0
    for ep in range(epochs):
        if not (ep == 0 and skip): random.Random(ep).shuffle(rows)
        for k, r in enumerate(rows):
            b = encode(r)
            if b["input_ids"].shape[1] > max_len: skipped += 1; continue
            ck_now = ckpt or b["input_ids"].shape[1] > 3000   # long sequences: checkpoint (the 262k-vocab logits alone are ~5 GB at 5000 tokens)
            if ck_now != ck_state[0]:
                if ck_now: model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False}); model.enable_input_require_grads()
                else: model.gradient_checkpointing_disable()
                ck_state[0] = ck_now
            b = {kk: (v.to("cuda") if hasattr(v, "to") else v) for kk, v in b.items()}
            if "pixel_values" in b: b["pixel_values"] = b["pixel_values"].to(torch.bfloat16)
            tw = b.pop("token_weights", None); wcount += tw is not None
            try:
                if tw is None: loss = model(**b).loss
                else:   # weighted token CE, per-example normalised (sum w*ce / sum w), same scale as the HF mean loss
                    lab = b.pop("labels"); lg = model(**b).logits[0, :-1]; tgt = lab[0, 1:].to(lg.device); w = tw[0, 1:].to(lg.device)
                    keep = tgt != -100; lg, tgt, w = lg[keep], tgt[keep], w[keep]; num = lg.new_zeros((), dtype=torch.float32)
                    for c in range(0, lg.shape[0], 1024):
                        num = num + (torch.nn.functional.cross_entropy(lg[c:c + 1024].float(), tgt[c:c + 1024], reduction="none") * w[c:c + 1024]).sum()
                    loss = num / w.sum().clamp(min=1.0); del lg
            except torch.OutOfMemoryError:   # a very long Kannada page: drop it, free memory, carry on
                nan_skips += 1; seen += 1; del b; torch.cuda.empty_cache()
                if seen % grad_accum == 0: opt.zero_grad(set_to_none=True)
                continue
            if not torch.isfinite(loss):   # one bad batch must not poison the weights (26B run produced a NaN at ~step 405)
                nan_skips += 1; seen += 1
                if seen % grad_accum == 0: opt.zero_grad(set_to_none=True)
                continue
            try: (loss / grad_accum).backward()
            except torch.OutOfMemoryError:
                nan_skips += 1; seen += 1; del loss, b; torch.cuda.empty_cache(); opt.zero_grad(set_to_none=True); continue
            run_loss += loss.item(); run_n += 1; seen += 1; tok += b["input_ids"].shape[1]
            if seen % grad_accum == 0:
                gn = torch.nn.utils.clip_grad_norm_(params, 1.0)
                if torch.isfinite(gn): opt.step()
                else: nan_skips += 1
                sched.step(); opt.zero_grad(set_to_none=True); step += 1
                if step % 100 == 0 and save:
                    model.save_pretrained(f"{VOL_PATH}/adapters/{out}-step")
                    torch.save(dict(opt=opt.state_dict(), step=step, consumed=(skip if ep == 0 else 0) + k + 1), f"{VOL_PATH}/adapters/{out}-step/opt.pt"); vol.commit()
                if step % print_every == 0:
                    print(f"ep {ep} step {step}/{total} loss {run_loss / run_n:.4f} tok/s {tok / (time.time() - t0):.0f} elapsed {time.time() - t0:.0f}s skipped {skipped} nan_skips {nan_skips} seg_bad {seg_bad[0]} weighted_rows {wcount}", flush=True); run_loss = 0.0; run_n = 0
    if not save: return dict(examples=len(rows), steps=step, wall_s=time.time() - t0, tokens=tok, tok_s=tok / (time.time() - t0), skipped=skipped, peak_gb=torch.cuda.max_memory_allocated() / 1e9)
    model.save_pretrained(f"{VOL_PATH}/adapters/{out}")
    # merge into a full model dir that vLLM can load
    model = model.merge_and_unload()
    dest = f"{VOL_PATH}/{out}"; os.makedirs(dest, exist_ok=True)
    model.save_pretrained(dest, safe_serialization=True); proc.save_pretrained(dest)
    vol.commit()
    return dict(examples=len(rows), epochs=epochs, steps=step, wall_s=time.time() - t0, tokens=tok, skipped=skipped, out=out)


@app.function(image=image, gpu="A100-80GB", volumes={VOL_PATH: vol, DATA_PATH: data}, timeout=6 * 3600)
def train_a100(key: str, out: str, setname: str = "v1", epochs: int = 2, lr: float = 1e-4, rank: int = 16, max_len: int = 5000, grad_accum: int = 16, limit: int = 0, ckpt: bool = True, print_every: int = 5, save: bool = True, init: str = "", skip: int = 0, resume: bool = False, vision: bool = False):
    return _train(key, out, setname, epochs, lr, rank, max_len, grad_accum, limit, ckpt, print_every, save, init, skip, resume, vision)


@app.function(image=image, gpu="H100", volumes={VOL_PATH: vol, DATA_PATH: data}, timeout=24 * 3600)
def train_h100(key: str, out: str, setname: str = "v1", epochs: int = 2, lr: float = 1e-4, rank: int = 16, max_len: int = 5000, grad_accum: int = 16, limit: int = 0, ckpt: bool = True, print_every: int = 5, save: bool = True, init: str = "", skip: int = 0, resume: bool = False, vision: bool = False):
    return _train(key, out, setname, epochs, lr, rank, max_len, grad_accum, limit, ckpt, print_every, save, init, skip, resume, vision)


@app.local_entrypoint()
def train(key: str, out: str, setname: str = "v1", epochs: int = 2, gpu: str = "a100", limit: int = 0, ckpt: bool = True, print_every: int = 5, save: bool = True, grad_accum: int = 16, lr: float = 1e-4, init: str = "", skip: int = 0, resume: bool = False, vision: bool = False):
    fn = {"a100": train_a100, "h100": train_h100}[gpu]
    print(fn.remote(key, out, setname, epochs, limit=limit, ckpt=ckpt, print_every=print_every, save=save, grad_accum=grad_accum, lr=lr, init=init, skip=skip, resume=resume, vision=vision))
