"""Modal CPU fan-out for synthetic Kannada pages. App mrd-synth, volume mrd-medgemma-data (assets under /data/assets, output /data/<out>/).
modal run medgemma/mrd_synth.py --out v4syn --total 20000 --chunk 250
Text pool = kn Wikipedia (CC BY-SA 4.0) + Even-internal Karya/blog text + catalogued form lines (no patient data)."""
import modal, os
app = modal.App("mrd-synth")
vol = modal.Volume.from_name("mrd-medgemma-data")
here = os.path.dirname(os.path.abspath(__file__))
img = (modal.Image.debian_slim(python_version="3.11").apt_install("libfribidi0", "libharfbuzz0b", "libraqm0").pip_install("pillow")
       .add_local_file(os.path.join(here, "synth_kn.py"), "/app/synth_kn.py"))

@app.function(image=img, volumes={"/data": vol}, cpu=2, timeout=3000, max_containers=64)
def render(start: int, n: int, seed: int, out: str):
    import subprocess, glob
    pr = glob.glob("/data/assets/**/prompt.txt", recursive=True)[0]
    env = dict(os.environ, SYN_K=os.path.dirname(pr))
    o = f"/data/{out}"; os.makedirs(o, exist_ok=True)
    r = subprocess.run(["python", "/app/synth_kn.py", o, str(start), str(n), str(seed)], env=env, capture_output=True, text=True)
    if r.returncode: raise RuntimeError(r.stderr[-800:])
    vol.commit(); return n

@app.local_entrypoint()
def main(out: str = "v4syn", total: int = 20000, chunk: int = 250, seed: int = 100):
    args = [(s, min(chunk, total - s), seed + s // chunk, out) for s in range(0, total, chunk)]
    done = sum(render.starmap(args))
    print("rendered", done, "->", f"/data/{out}")


# ---- assemble round-4 set /data/v4 from v3 (replay + all Kannada), synthetic printed, Mozhi
@app.function(image=img, volumes={"/data": vol}, cpu=4, memory=8192, timeout=3000)
def assemble(n_replay: int = 3500, n_syn: int = 8000, n_moz_pages: int = 3000, n_moz_crops: int = 1500, out: str = "v4"):
    import json, random, shutil, os, glob
    rnd = random.Random(4); o = f"/data/{out}"; os.makedirs(o + "/imgs", exist_ok=True)
    v3 = [json.loads(l) for l in open("/data/v3/train.jsonl")]
    kn = [r for r in v3 if r.get("stratum") == "kannada"]; kn_ids = {r["id"].split("#")[0] for r in kn}
    others = [r for r in v3 if r["id"].split("#")[0] not in kn_ids]
    rnd.shuffle(others); rep = others[:n_replay]
    for r in kn + rep:
        src = f"/data/v3/imgs/{r['image']}"
        if not os.path.exists(f"{o}/imgs/{r['image']}"): shutil.copy(src, f"{o}/imgs/{r['image']}")
    syn = [json.loads(l) for f in sorted(glob.glob("/data/v4syn/synth_*.jsonl")) for l in open(f)]; rnd.shuffle(syn); syn = syn[:n_syn]
    for r in syn: shutil.copy(f"/data/v4syn/imgs/{r['image']}", f"{o}/imgs/{r['image']}")
    moz = [json.loads(l) for f in sorted(glob.glob("/data/v4moz/moz_*.jsonl")) for l in open(f)]
    mp = [r for r in moz if r["stratum"] == "kannada_moz"]; mc = [r for r in moz if r["stratum"] == "kannada_moz_crop"]; rnd.shuffle(mp); rnd.shuffle(mc)
    mz = mp[:n_moz_pages] + mc[:n_moz_crops]
    for r in mz: shutil.copy(f"/data/v4moz/imgs/{r['image']}", f"{o}/imgs/{r['image']}")
    rows = kn + rep + syn + mz; rnd.shuffle(rows)
    with open(f"{o}/train.jsonl", "w") as f:
        for r in rows: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    shutil.copy("/data/v3/val.jsonl", f"{o}/val.jsonl")
    for r in [json.loads(l) for l in open(f"{o}/val.jsonl")]:
        p = f"/data/v3/imgs/{r['image']}"
        if os.path.exists(p) and not os.path.exists(f"{o}/imgs/{r['image']}"): shutil.copy(p, f"{o}/imgs/{r['image']}")
    vol.commit()
    return dict(total=len(rows), kannada_real=len(kn), replay=len(rep), synth=len(syn), moz_pages=len(mp[:n_moz_pages]), moz_crops=len(mc[:n_moz_crops]))

@app.local_entrypoint()
def build():
    print(assemble.remote())
