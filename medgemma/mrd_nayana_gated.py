"""Pull Kannada parts of the 6 gated Nayana / bench datasets into volume mrd-kannada-data (/k/<dest>).
Token is read from the launching shell's HF_TOKEN env (from ~/.huggingface/token) and passed as an ephemeral secret; never printed or stored.
HF_TOKEN=$(cat ~/.huggingface/token) modal run --detach medgemma/mrd_nayana_gated.py"""
import os, modal
app = modal.App("mrd-nayana-gated")
vol = modal.Volume.from_name("mrd-kannada-data", create_if_missing=True)
img = modal.Image.debian_slim(python_version="3.11").pip_install("huggingface_hub[hf_transfer]").env({"HF_HUB_ENABLE_HF_TRANSFER": "1"})
JOBS = [
    ("Nayana-cognitivelab/Nayana-DocOCR-kn-14k-v2-arxiv", "nayana_dococr_kn_14k", ["data/*"]),
    ("Nayana-cognitivelab/Nayana-OCR-kn-1-tar", "nayana_ocr_kn_1_tar", ["data/*"]),
    ("Nayana-cognitivelab/Nayana-OCR-kn-86k-v2-arxiv", "nayana_ocr_kn_86k", ["data/*"]),
    ("Nayana-cognitivelab/Nayana-DocOCR-bn-gu-hi-kn-15k-v1-pubmed", "nayana_pubmed_kn", ["data/kn-*"]),
    ("Nayana-cognitivelab/NayanaDocs-Indic-45k-webdataset", "nayanadocs_indic_kn", ["kn/*"]),
    ("meharuhanzz/OCR-Bench1000-Kannada", "bench1000_kn_EVAL", ["*"]),
]
sec = modal.Secret.from_dict({"HF_TOKEN": os.environ.get("HF_TOKEN", "")})

@app.function(image=img, secrets=[sec], volumes={"/k": vol}, timeout=6 * 3600, cpu=4, memory=8192)
def pull(i: int):
    from huggingface_hub import snapshot_download
    repo, dest, pats = JOBS[i]
    p = snapshot_download(repo, repo_type="dataset", allow_patterns=pats + ["README*", "LICENSE*"], local_dir=f"/k/{dest}", token=os.environ["HF_TOKEN"], max_workers=8)
    vol.commit()
    tot = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(p) for f in fs if ".cache" not in d)
    return dest, round(tot / 1e9, 2)

@app.local_entrypoint()
def main():
    for r in pull.map(range(len(JOBS))): print(r)
