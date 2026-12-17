"""Rebuild models/registry.json from manifest.json files of preserved adapters (R2). usage: build_registry.py DIR_WITH_<name>/manifest.json ..."""
import sys, json, os
reg = {"remote": "box:tailnet-box/models/medgemma-mrd", "rclone_config": "~/.config/tailnet-box/rclone.conf", "versions": {}}
for p in sys.argv[1:]:
    m = json.load(open(p)); ocr = m["bench_vs_sonnet_opus"].get("OCR: ALL", {})
    reg["versions"][m["name"]] = {"r2_path": m["r2_path"], "base_model": m["base_model"], "base_revision": m["base_revision"],
        "files": {k: v["sha256"] for k, v in m["adapter_files"].items()}, "bytes": sum(v["bytes"] for v in m["adapter_files"].values()),
        "git_commit": m["git_commit"], "bench_ocr_all": ocr, "production": False, "merged_bf16": None}
json.dump(reg, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "registry.json"), "w"), indent=1)
print(len(reg["versions"]), "versions")
