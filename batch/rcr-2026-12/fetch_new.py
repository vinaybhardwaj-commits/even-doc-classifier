import json, os
from concurrent.futures import ThreadPoolExecutor
from google.cloud import storage
H=os.path.expanduser("~/rcr"); b=storage.Client(project="clinical-infra").bucket("clinical-infra-mrd-drive-mirror")
R=[json.loads(l) for l in open(f"{H}/manifest.jsonl")]
new={r["sha256"]:r for r in R if r.get("status")=="uploaded"}
with open(f"{H}/route_manifest.jsonl","w") as f:
    for s,r in new.items(): f.write(json.dumps({"sha256":s,"kind":r.get("kind","unknown")})+"\n")
def get(r):
    p=f"{H}/objects/{r['sha256']}"
    if not os.path.exists(p): b.blob(r["object"]).download_to_filename(p)
with ThreadPoolExecutor(32) as ex: list(ex.map(get,new.values()))
print("new files", len(new), flush=True)
