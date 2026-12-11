"""Pull Kannada parts of the Nayana/Cognitive-Lab datasets straight into volume mrd-kannada-data (/k/<name>). Token comes from Modal secret hf-vrbeven; never printed.
modal run mrd_nayana.py --repo Cognitive-Lab/NayanaOCR_Corpus_2025 --pattern 'kn/*' --dest nayana_corpus"""
import modal
app = modal.App("mrd-nayana")
vol = modal.Volume.from_name("mrd-kannada-data", create_if_missing=True)
img = modal.Image.debian_slim(python_version="3.11").pip_install("huggingface_hub[hf_transfer]").env({"HF_HUB_ENABLE_HF_TRANSFER": "1"})

@app.function(image=img, secrets=[modal.Secret.from_name("hf-vrbeven")], volumes={"/k": vol}, timeout=24 * 3600, cpu=4, memory=8192)
def pull(repo: str, pattern: str, dest: str):
    import os
    from huggingface_hub import snapshot_download
    p = snapshot_download(repo, repo_type="dataset", allow_patterns=[x for x in pattern.split(",")] + ["README*", "LICENSE*"], local_dir=f"/k/{dest}", token=os.environ["HF_TOKEN"], max_workers=8)
    vol.commit()
    tot = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(p) for f in fs)
    return dest, round(tot / 1e9, 2)

@app.local_entrypoint()
def main(repo: str, pattern: str, dest: str):
    print(pull.remote(repo, pattern, dest))
