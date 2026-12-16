"""P1 on Modal: measure-only read of held-out backlog pages with the round-7 adapter (ft/26b-r7). Writes /data/r8/p1/shard_NNN.jsonl (form_code, blank, title_text, identity; NO transcription, NO training rows).
deploy: modal deploy medgemma/r8_p1.py ; start: python medgemma/r8_p1_spawn.py <pool.txt> (Function.spawn per shard; the driver exits at once)"""
import json, modal, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mrd_medgemma as M
app = modal.App("mrd-r8-p1")
img = M.infer_image.add_local_python_source("mrd_medgemma")
@app.cls(gpu="A100-80GB", image=img, secrets=[M.hf], volumes={M.VOL_PATH: M.vol, M.DATA_PATH: M.data}, timeout=7200, scaledown_window=60, max_containers=8)
class P1(M._Base):
    key: str = modal.parameter(default="ft/26b-r7")
    max_len: int = modal.parameter(default=16384)
    @modal.method()
    def shard(self, name: str, ids: list, system: str, guided: dict, chunk: int = 32, max_tokens: int = 5000):
        import time
        out = []; t0 = time.time()
        for s in range(0, len(ids), chunk):
            items = [dict(id=i, system=system, user="Process this page.", jpegs=[open(f"/data/r6/imgs/{i}.jpg", "rb").read()]) for i in ids[s:s + chunk]]
            r = self._run_batch(items, max_tokens=max_tokens, loop_guard=True, guided_json=guided)
            for x in r["results"]:
                try: j = json.loads(x["text"])
                except Exception: j = {}
                out.append(dict(id=x["id"], form_code=j.get("form_code"), blank=j.get("blank"), title_text=j.get("title_text"), identity=j.get("identity") if isinstance(j.get("identity"), dict) else {}, finish=x["finish"], out_tok=x["out_tok"], parsed=bool(j)))
        os.makedirs("/data/r8/p1", exist_ok=True)
        with open(f"/data/r8/p1/{name}.jsonl", "w") as f:
            for r in out: f.write(json.dumps(r) + "\n")
        M.data.commit(); return dict(name=name, n=len(out), wall_s=time.time() - t0)
