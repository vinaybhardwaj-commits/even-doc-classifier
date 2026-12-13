"""Backup rule (.bc/TRAINING-CYCLE.md, 13 Dec 2026): the exact training/eval set of a round -> R2 datasets/medgemma-mrd/<round>/ (never git).
 1. Modal CPU: image manifest for /data/<set> (sha256 + bytes per referenced image; pages named <objectsha>_<page>.jpg are BY REFERENCE to gs://clinical-infra-mrd-drive-mirror/objects/<objectsha> page <n>, rendered 120 dpi, long side <= 1600;
    every other image (synthetic Kannada, Mozhi, v3 crops ...) is tarred into /data/_backup/<set>_extra.tar because it exists nowhere else).
 2. local: train/val/sel jsonl + manifest + extra tar fetched, SHA-256 of every file written to manifest.json, rclone to R2, rclone check.
usage: modal run medgemma/backup_sets.py::manifest --setname r6        # step 1 (writes /data/_backup/r6_images.json and r6_extra.tar)
       python3 medgemma/backup_sets.py fetch r6 [eval]                 # step 2 (needs the modal CLI + rclone); eval = also copy the eval inputs (blind lists, kn100 reference ids; no images)"""
import os, sys, json, hashlib, subprocess
try:
    import modal
    app = modal.App("mrd-backup"); vol = modal.Volume.from_name("mrd-medgemma-data")
    @app.function(image=modal.Image.debian_slim(python_version="3.11"), volumes={"/data": vol}, cpu=2, memory=4096, timeout=3000)
    def image_manifest(setname: str):
        import tarfile, re
        o = f"/data/{setname}"; seen = {}
        for name in ("train", "val"):
            for l in open(f"{o}/{name}.jsonl"):
                r = json.loads(l); p = os.path.normpath(f"{o}/imgs/{r['image']}"); seen[p] = r["image"]
        os.makedirs("/data/_backup", exist_ok=True); man = []; extra = tarfile.open(f"/data/_backup/{setname}_extra.tar", "w"); miss = []
        for p, rel in sorted(seen.items()):
            if not os.path.exists(p): miss.append(rel); continue
            h = hashlib.sha256(open(p, "rb").read()).hexdigest(); b = os.path.basename(p); m = re.fullmatch(r"([0-9a-f]{64})_(\d{4})\.jpg", b)
            e = dict(image=rel, sha256=h, bytes=os.path.getsize(p))
            if m: e.update(ref=f"gs://clinical-infra-mrd-drive-mirror/objects/{m.group(1)}", page=int(m.group(2)), render="120 dpi, long side <= 1600, JPEG q85")
            else: e["in_tar"] = b; extra.add(p, arcname=b)
            man.append(e)
        extra.close(); json.dump(dict(set=setname, images=man, missing=miss), open(f"/data/_backup/{setname}_images.json", "w")); vol.commit()
        return dict(images=len(man), by_reference=sum("ref" in e for e in man), tarred=sum("in_tar" in e for e in man), missing=len(miss))
    @app.local_entrypoint()
    def manifest(setname: str = "r6"): print(image_manifest.remote(setname))
except ImportError:
    pass
R2 = "box:tailnet-box/datasets/medgemma-mrd"; RC = ["rclone", "--config", os.path.expanduser("~/.config/tailnet-box/rclone.conf")]
def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""): h.update(c)
    return h.hexdigest()
def fetch(rnd, with_eval=False):
    d = os.path.expanduser(f"~/rcr/backup/datasets/{rnd}"); os.makedirs(d, exist_ok=True); M = os.path.expanduser("~/modal-venv/bin/modal")
    files = ["train.jsonl", "val.jsonl"] + (["sel.jsonl"] if rnd in ("r6", "r7") else [])
    for f in files: subprocess.run([M, "volume", "get", "--force", "mrd-medgemma-data", f"/{rnd}/{f}", f"{d}/{f}"], check=True)
    for f in (f"{rnd}_images.json", f"{rnd}_extra.tar"): subprocess.run([M, "volume", "get", "--force", "mrd-medgemma-data", f"/_backup/{f}", f"{d}/{f}"], check=True)
    R = os.path.expanduser("~/rcr")
    for f in (f"medgemma/{rnd}/labels.jsonl", f"medgemma/{rnd}/summary.json", f"medgemma/{rnd}/funnel.json", f"medgemma/{rnd}/render_list.txt"):
        if os.path.exists(f"{R}/{f}"): subprocess.run(["cp", f"{R}/{f}", f"{d}/label_{os.path.basename(f)}"], check=True)
    if with_eval:
        for f in ("medgemma/r5/eval_list.txt", "medgemma/r4/blind_keys_r5.json", "medgemma/r4/blind_keys_r5_OURS_do_not_show_lanes.json", "kn100/reference.json", "student/data/manifest.jsonl"):
            if os.path.exists(f"{R}/{f}"): subprocess.run(["cp", f"{R}/{f}", f"{d}/eval_{f.replace('/', '__')}"], check=True)
    man = {os.path.basename(p): dict(sha256=sha_file(p), bytes=os.path.getsize(p)) for p in sorted(os.path.join(d, x) for x in os.listdir(d)) if not p.endswith("manifest.json")}
    json.dump(dict(round=rnd, files=man, note="images by reference: see <round>_images.json (gs://clinical-infra-mrd-drive-mirror/objects/<sha> page n); non-referenced images are in <round>_extra.tar"), open(f"{d}/manifest.json", "w"), indent=1)
    subprocess.run(RC + ["copy", d, f"{R2}/{rnd}/"], check=True); r = subprocess.run(RC + ["check", d, f"{R2}/{rnd}/"], capture_output=True, text=True); print(rnd, "->", f"{R2}/{rnd}/", "check rc", r.returncode, r.stderr.strip().splitlines()[-1:])
if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[1] == "fetch": fetch(sys.argv[2], len(sys.argv) > 3 and sys.argv[3] == "eval")
