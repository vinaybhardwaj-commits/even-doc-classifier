import modal
app = modal.App("mrd-medgemma-probe")
image = modal.Image.debian_slim(python_version="3.12").pip_install("huggingface_hub")
@app.function(image=image, secrets=[modal.Secret.from_name("ddi-hf")], timeout=300)
def probe():
    import os
    from huggingface_hub import HfApi
    tok = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    api = HfApi(token=tok)
    for q in ("medgemma", "gemma-4", "gemma-3n"):
        for m in api.list_models(author="google", search=q, limit=50):
            print(m.id, getattr(m, "gated", None), m.pipeline_tag)
    for mid in ("google/medgemma-2-26B-A4B-it", "google/medgemma-2-E4B-it"):
        try:
            i = api.model_info(mid, files_metadata=True); print(mid, "OK", sum(s.size or 0 for s in i.siblings)/1e9, "GB")
        except Exception as e: print(mid, "ERR", str(e)[:100])
