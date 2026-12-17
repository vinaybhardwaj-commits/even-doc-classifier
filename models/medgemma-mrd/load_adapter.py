"""Pull a preserved MedGemma adapter from R2 by version and verify sha256 against models/registry.json.
usage: python load_adapter.py <version e.g. 26b-v3> <dest_dir>   (needs rclone + the tailnet-box rclone config; weights are never in git)"""
import sys, os, json, hashlib, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()
def load(version, dest):
    reg = json.load(open(os.path.join(HERE, "..", "registry.json"))); v = reg["versions"][version]
    cfg = os.path.expanduser(reg["rclone_config"]); os.makedirs(dest, exist_ok=True)
    subprocess.run(["rclone", "--config", cfg, "copy", "--checksum", v["r2_path"] if v["r2_path"].startswith("box:") else reg["remote"] + "/" + v["r2_path"].split("medgemma-mrd/")[-1], dest], check=True)
    for fn, want in v["files"].items():
        got = sha(os.path.join(dest, fn))
        if got != want: raise SystemExit(f"HASH MISMATCH {fn}: {got} != {want}")
    return dest, v
if __name__ == "__main__":
    d, v = load(sys.argv[1], sys.argv[2]); print("ok", sys.argv[1], "base", v["base_model"], v["base_revision"][:8], "->", d)
