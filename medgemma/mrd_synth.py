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
