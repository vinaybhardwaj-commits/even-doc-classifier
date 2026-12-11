"""Train the student page classifier on Modal. Run: modal run --detach train.py --tag cnt --arch convnext_tiny [--hdr 1] [--epochs 10]
Reads /vol/data/{manifest.jsonl,thumbs.tar,hdr.tar} from Volume mrd-student-v1; writes /vol/runs/<tag>/{best.pt,classes.json,logits_<split>.npz,log.json}.
Two heads: form (>=20 train pages else RARE_<family>) and L1 (pulse_class). Optional header-crop stream shares the backbone."""
import json, os, time
import modal

app = modal.App("student-cls-v1")
vol = modal.Volume.from_name("mrd-student-v1", create_if_missing=True)
image = (modal.Image.debian_slim(python_version="3.11").pip_install("torch==2.4.1", "torchvision==0.19.1", "timm==1.0.9", "pillow", "numpy", "huggingface_hub==0.25.2", "safetensors"))
GPU = os.environ.get("STUDENT_GPU", "L4")
PRICE = {"L4": 0.80, "A10G": 1.10}   # USD/hour list price, GPU only (CPU/mem extra, see results doc)
S = 512; HW, HH = 640, 120

def build(arch, nf, nl1, hdr):
    import torch, torch.nn as nn, timm
    class Net(nn.Module):
        def __init__(s):
            super().__init__()
            s.b = timm.create_model(arch, pretrained=True, num_classes=0, in_chans=1)
            d = s.b.num_features; s.hdr = hdr; din = d * (2 if hdr else 1)
            s.drop = nn.Dropout(0.2); s.form = nn.Linear(din, nf); s.l1 = nn.Linear(din, nl1)
        def forward(s, x, h=None):
            f = s.b(x)
            if s.hdr: f = torch.cat([f, s.b(h)], 1)
            f = s.drop(f); return s.form(f), s.l1(f)
    return Net()

@app.function(image=image, gpu=GPU, volumes={"/vol": vol}, timeout=3 * 3600, cpu=8, memory=32768)
def train(tag: str, arch: str = "convnext_tiny", hdr: int = 0, epochs: int = 10, bs: int = 48, lr: float = 3e-4, limit: int = 0):
    import subprocess, random, collections, numpy as np, torch, torch.nn.functional as F
    from PIL import Image
    t0 = time.time(); out = f"/vol/runs/{tag}"; os.makedirs(out, exist_ok=True)
    loc = "/tmp/d"; os.makedirs(loc, exist_ok=True)
    for t in ("thumbs", "hdr"): subprocess.run(["tar", "-xf", f"/vol/data/{t}.tar", "-C", loc], check=True)
    rows = [json.loads(l) for l in open("/vol/data/manifest.jsonl")]
    if limit: rows = [r for r in rows if hash(r["sha"]) % 100 < limit]
    tr = [r for r in rows if r["split"] == "train"]
    cnt = collections.Counter(r["form_code"] for r in tr); fam = {r["form_code"]: r["family"] for r in rows}
    f2c = {f: (f if cnt[f] >= 20 else f"RARE_{fam[f]}") for f in fam}
    classes = sorted(set(f2c.values())); l1s = sorted({r["l1"] for r in rows if r["l1"]})
    ci = {c: i for i, c in enumerate(classes)}; li = {c: i for i, c in enumerate(l1s)}
    json.dump(dict(classes=classes, l1=l1s, f2c=f2c), open(f"{out}/classes.json", "w"))
    for r in rows: r["y"] = ci[f2c[r["form_code"]]]; r["y1"] = li.get(r["l1"], -100)
    print(f"[{time.time()-t0:.0f}s] rows {len(rows)} train {len(tr)} classes {len(classes)} l1 {len(l1s)}", flush=True)

    def load(path, size, pad=255):
        im = Image.open(path).convert("L"); w, h = im.size; s = min(size[0] / w, size[1] / h)
        im = im.resize((max(1, round(w * s)), max(1, round(h * s))), Image.BILINEAR)
        c = Image.new("L", size, pad); c.paste(im, (0, 0)); return c   # top-left aligned so header stays at the top
    class DS(torch.utils.data.Dataset):
        def __init__(s, rs, aug): s.rs, s.aug = rs, aug
        def __len__(s): return len(s.rs)
        def __getitem__(s, i):
            r = s.rs[i]; k = r["key"]; im = load(f"{loc}/thumbs/{k}.jpg", (S, S))
            if s.aug:
                import random as R
                im = im.rotate(R.uniform(-2, 2), fillcolor=255, resample=Image.BILINEAR)
                dx, dy = R.randint(-12, 12), R.randint(-12, 12); im = im.transform(im.size, Image.AFFINE, (1, 0, dx, 0, 1, dy), fillcolor=255)
            x = (torch.from_numpy(np.asarray(im, dtype=np.float32)) / 255 - 0.5) / 0.25
            if s.aug: x = x * (1 + 0.2 * (random.random() - 0.5)) + 0.2 * (random.random() - 0.5)
            x = x[None]
            h = None
            if hdr:
                hi = load(f"{loc}/hdr/{k}.jpg", (HW, HH)); h = ((torch.from_numpy(np.asarray(hi, dtype=np.float32)) / 255 - 0.5) / 0.25)[None]
            return (x, h if hdr else torch.zeros(1), r["y"], r["y1"], i)
    dev = "cuda"; net = build(arch, len(classes), len(l1s), hdr).to(dev).to(memory_format=torch.channels_last)
    w = np.array([cnt[r["form_code"]] if False else 0 for r in tr], dtype=np.float64)
    ycnt = collections.Counter(r["y"] for r in tr); w = np.array([ycnt[r["y"]] ** -0.5 for r in tr])   # sqrt class-balanced sampling
    sampler = torch.utils.data.WeightedRandomSampler(torch.tensor(w), num_samples=len(tr), replacement=True)
    dl = torch.utils.data.DataLoader(DS(tr, True), batch_size=bs, sampler=sampler, num_workers=8, drop_last=True, persistent_workers=True, prefetch_factor=4)
    def loader(sp):
        rs = [r for r in rows if r["split"] == sp]
        return rs, torch.utils.data.DataLoader(DS(rs, False), batch_size=96, num_workers=8, shuffle=False)
    opt = torch.optim.AdamW(net.parameters(), lr=lr, weight_decay=0.05)
    steps = epochs * len(dl); sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=steps, pct_start=0.1)
    def predict(sp):
        rs, d = loader(sp); net.eval(); LF, L1 = [], []
        with torch.no_grad(), torch.autocast("cuda", dtype=torch.bfloat16):
            for x, h, *_ in d:
                lf, l1 = net(x.to(dev).contiguous(memory_format=torch.channels_last), h.to(dev) if hdr else None); LF.append(lf.float().cpu()); L1.append(l1.float().cpu())
        return rs, torch.cat(LF).numpy(), torch.cat(L1).numpy()
    log = []; best = -1
    for ep in range(epochs):
        net.train(); tl = 0; n = 0; te = time.time()
        for x, h, y, y1, _ in dl:
            x = x.to(dev, non_blocking=True).contiguous(memory_format=torch.channels_last)
            with torch.autocast("cuda", dtype=torch.bfloat16):
                lf, l1 = net(x, h.to(dev) if hdr else None)
                loss = F.cross_entropy(lf.float(), y.to(dev)) + 0.5 * F.cross_entropy(l1.float(), y1.to(dev), ignore_index=-100)
            opt.zero_grad(set_to_none=True); loss.backward(); torch.nn.utils.clip_grad_norm_(net.parameters(), 2.0); opt.step(); sched.step()
            tl += loss.item(); n += 1
        rs, lf, l1 = predict("val"); acc = float(np.mean(lf.argmax(1) == np.array([r["y"] for r in rs])))
        acc1 = float(np.mean(l1.argmax(1) == np.array([r["y1"] for r in rs])))
        log.append(dict(epoch=ep, loss=tl / n, val_form_acc=acc, val_l1_acc=acc1, epoch_s=time.time() - te)); print(log[-1], flush=True)
        if acc > best: best = acc; torch.save(net.state_dict(), f"{out}/best.pt")
        json.dump(log, open(f"{out}/log.json", "w")); vol.commit()
    net.load_state_dict(torch.load(f"{out}/best.pt"))
    for sp in ("val", "test", "test_blind"):
        rs, lf, l1 = predict(sp)
        np.savez_compressed(f"{out}/logits_{sp}.npz", form=lf, l1=l1, keys=np.array([r["key"] for r in rs]))
    secs = time.time() - t0; cost = secs / 3600 * PRICE[GPU]
    json.dump(dict(log=log, best_val=best, seconds=secs, gpu=GPU, gpu_usd=cost, arch=arch, hdr=hdr), open(f"{out}/log.json", "w")); vol.commit()
    print(f"DONE best_val {best:.4f} seconds {secs:.0f} gpu_usd {cost:.2f}", flush=True)
    return dict(best_val=best, seconds=secs, gpu_usd=cost)

@app.local_entrypoint()
def main(tag: str, arch: str = "convnext_tiny", hdr: int = 0, epochs: int = 10, limit: int = 0, bs: int = 48):
    print(train.remote(tag, arch, hdr, epochs, bs=bs, limit=limit))
