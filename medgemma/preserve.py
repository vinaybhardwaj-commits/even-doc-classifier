"""Preserve a trained adapter: manifest.json + rclone --checksum copy to box:tailnet-box/models/medgemma-mrd/<round>-<variant>/ (never weights in git).
usage: preserve.py <name> (e.g. e4b-v1)  [--dir ADAPTER_DIR] [--no-upload]
Reads: results/MEDGEMMA-2026-12-11.md (bench), ~/rcr/medgemma/train*/ (data), Modal volume hub snapshots (exact HF revisions)."""
import sys, os, json, hashlib, subprocess, re, glob, time, argparse
HOME = os.path.expanduser("~"); WT = os.path.join(HOME, "wt/medgemma-mrd-build")
RCLONE = ["rclone", "--config", HOME + "/.config/tailnet-box/rclone.conf"]
REMOTE = "box:tailnet-box/models/medgemma-mrd"
BASE = {"e4b": ("google/medgemma-2-E4B-it", "394ee9f08c07a240872abc64a7b63e0bb8cbc13b"),
        "26b": ("google/medgemma-2-26B-A4B-it", "7b3cfd24a9016d61812993108993b225c840f38e"),
        "ctl": ("google/gemma-4-E4B-it", "4ecc2ba63bcac23ba4a767fc87025b1450f84c9c")}
SETS = {"v1": ("train", 1), "v2": ("train2", 2), "v3": ("train3", 3), "v4": (None, 4), "v5": (None, 5), "v6": (None, 6), "v7": (None, 7)}
BENCH = {"e4b-v1": "ft_e4b", "26b-v1": "ft_26b", "ctl-v1": "ft_ctl", "e4b-v2": "ft_e4b_v2", "e4b-v3": "ft_e4b_v3", "26b-v3": "ft_26b_v3", "26b-v4": "ft_26b_v4", "26b-r5": "ft_26b_r5", "26b-r6": "ft_26b_r6", "26b-r7": "ft_26b_r7"}
EPOCHS = {"e4b-v1": 2, "ctl-v1": 2, "26b-v1": 1, "e4b-v2": 1, "e4b-v3": 1, "26b-v3": 1, "26b-v4": 1, "26b-r5": 1, "26b-r6": 1, "26b-r7": 1}
LICENCES = {"kn Wikipedia": "CC BY-SA 4.0", "Nayana OCR corpus 2025 (Kannada)": "CC BY-NC-4.0; used on owner's instruction 11 Dec 2026; commercial-use permission from Cognitive Lab pending",
            "Mozhi (darknight054/indic-mozhi-ocr)": "licence unstated; used on owner's instruction 11 Dec 2026", "KannadaLit4NLP": "CC BY 4.0",
            "EHRC/EHBR scanned records, Opus/Sonnet teacher transcriptions": "Even-internal patient data (approved by Dr Bhardwaj), stays on t4/Modal/R2"}
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()
def bench(name):
    eng = BENCH.get(name); out = {}
    if not eng: return out
    sec = None
    for l in open(f"{WT}/results/" + ("MEDGEMMA-R7-2026-12-13.md" if name == "26b-r7" else "MEDGEMMA-2026-12-11.md")):
        m = re.match(r"### (OCR: \w+|Extraction: \w+)", l)
        if m: sec = m.group(1); continue
        c = [x.strip() for x in l.strip().strip("|").split("|")]
        if sec and c and c[0] in (eng, "sonnet", "opus"): out.setdefault(sec, {})[c[0] if c[0] != eng else "this_model"] = c[1:]
    return out
def data_card(setname):
    if setname == "v7":
        return {"set": "r7 (page_v1 rows with the valid form codes in the system prompt, fields never null, transcription x3 only on Opus-teacher pages; plus plain extraction rows, plain read rows and Kannada rows)", "train_examples": 19352, "steps": 1209,
                "composition": {"page_v1_rows": 13059, "plain_extraction_rows": 2000, "discharge_summary_docs_in_extraction_rows": 697, "plain_read_rows": 2618, "kannada_pages_plus_plain_rows": 1675, "selected_real_pages": 13311, "ehrc_pages": 10044, "ehbr_pages": 3267, "unsure_label_pages": 201, "form_codes": 157},
                "label_policy": "per-code cap 100 + 2*sqrt(n-100); EHBR pages are the frozen round-6 records (EHBR source files removed after round 6), 276 EHBR UHIDs restored from the page-level link read; majority vote never triggered",
                "continued_from": "26b-r6 adapter (ft/26b-r6), lr 3e-5, 1 epoch / 1,209 steps; run 1 cancelled externally at step 985 (client killed, see REPORT.md), resumed from the step-900/1000 checkpoints via deployed app + Function.spawn",
                "split": "validation = 150 held-out files; blind lane keys, OCR-bench and docs-api-bench files, kn100 excluded; 70 of the 200 blind_x (EHBR) pages ARE in the r7 training set (not clean), the 200 blind_rcr pages are not",
                "sources": ["EHRC/EHBR teacher pages (Opus, Bedrock Sonnet, Sonnet) and pipeline labels", "synthetic printed Kannada, Mozhi, crops (as v4)"],
                "licences": {k: LICENCES[k] for k in ["Mozhi (darknight054/indic-mozhi-ocr)", "kn Wikipedia", "EHRC/EHBR scanned records, Opus/Sonnet teacher transcriptions"]}}
    if setname == "v6":
        return {"set": "r6 (dual mode: page_v1 JSON rows with transcription loss weight x3, plus plain-prompt read rows; identity abstention nulls)", "train_examples": 53410, "val_examples": 370,
                "composition": {"page_v1_rows_incl_kannada": 44909, "plain_prompt_read_rows": 8393, "kannada_rows_synthetic_mozhi_crops": 5675, "selected_real_pages": 39666, "eligible_pages": 81918, "eligible_pages_with_a_sonnet_or_opus_read": 54911, "dropped_by_per_form_code_cap_740": 17298,
                                "teacher_reads_of_selected_pages": {"opus": "about 5.1k", "bedrock_sonnet": "about 16.9k", "other_sonnet": "about 15.6k", "no_read_classification_only": "about 2.1k"}, "form_codes": 157},
                "label_policy": "UNSURE form_code only for low-agreement labels; issuer even/other/unknown with Altius=even; identity fields trained as explicit null when independent reads disagree or the UHID shape was not confirmed >= 20 times by the linker (2,010 UHID, 282 IP no, 198 name nulled); transcription precedence Opus > Bedrock Sonnet > other",
                "continued_from": "26b-v4 adapter, lr 7e-5, 1 epoch of 3,334 steps in two legs: steps 1-1740 (app ap-iIqUOgREsvaFkYZJi8abqC, cancelled externally at 05:04 IST 13 Dec), then exact resume from the step-1700 checkpoint with optimizer state and data order (app ap-HqckbILuYbKsY2xChz810g, 24 h timeout)",
                "split": "validation = 150 held-out files; blind lane keys, OCR-bench and docs-api-bench files, kn100 excluded from training",
                "sources": ["EHRC/EHBR teacher pages (Opus, Bedrock Sonnet, Sonnet) and pipeline labels", "synthetic printed Kannada, Mozhi, crops (as v4/r5)"],
                "licences": {k: LICENCES[k] for k in ["Mozhi (darknight054/indic-mozhi-ocr)", "kn Wikipedia", "EHRC/EHBR scanned records, Opus/Sonnet teacher transcriptions"]}}
    if setname == "v5":
        return {"set": "r5 (multi-task page_v1 JSON: form_code, blank, title_text, identity incl. issuer + relationship_marker, fields, transcription)", "train_examples": 26604, "val_examples": 303,
                "composition": {"real_ehrc_ehbr_page_rows": 20929, "kannada_rows_synthetic_mozhi_crops": 5675, "selected_real_pages": 23057, "ehrc_pages": 17730, "ehbr_pages": 5327, "unsure_label_pages": 2415, "pages_with_transcription": 13980, "pages_with_fields": 9668, "pages_with_identity": 15179, "form_codes": 157},
                "label_policy": "UNSURE form_code only for low-agreement labels; issuer even/other/unknown with Altius=even; loss masked on label segments that are missing (segment-masked multi-task trainer)",
                "continued_from": "26b-v4 adapter; run 1 lr 7e-5, 1,100 steps checkpointed (6 h function timeout at step ~1170 of 1663); resumed from the step-1100 adapter with lr 2e-5, --skip 17607 (optimizer state and warmup restart), 563 steps",
                "split": "validation = 150 held-out files; blind lane keys (200 EHRC + 200 EHBR pages), OCR-bench and docs-api-bench files, kn100 excluded from training",
                "sources": ["EHRC/EHBR teacher pages and pipeline labels", "synthetic printed Kannada, Mozhi, crops (as v4)"],
                "licences": {k: LICENCES[k] for k in ["Mozhi (darknight054/indic-mozhi-ocr)", "kn Wikipedia", "EHRC/EHBR scanned records, Opus/Sonnet teacher transcriptions"]}}
    if setname == "v4":
        return {"set": "v4", "train_examples": 16466, "composition": {"real_kannada_examples_from_v3": 466, "v3_replay": 3500, "synthetic_printed_kannada_pages": 8000, "mozhi_composed_pages": 3000, "mozhi_word_crops": 1500},
                "continued_from": "26b-v3 adapter (lr 5e-5); first run died of OOM at step ~285, resumed from step-200 adapter skipping 3200 examples (13,266 trained in the resumed run)",
                "split": "validation = v3 val; held out: kn100 (100 real Kannada pages), 200 OCR bench pages; none in training",
                "sources": ["v3 EHRC/EHBR teacher pages", "kn Wikipedia (CC BY-SA 4.0), Karya transcripts + blogs (Even-internal), form-catalogue Kannada lines (synthetic pages)", "Mozhi darknight054/indic-mozhi-ocr (licence unstated; used on owner's instruction 11 Dec 2026)"],
                "licences": {"mozhi": "licence unstated; used on owner's instruction 11 Dec 2026", "kn_wikipedia": "CC BY-SA 4.0"}}
    d = f"{HOME}/rcr/medgemma/{SETS[setname][0]}"; tr = [json.loads(l) for l in open(d + "/train.jsonl")]; va = [json.loads(l) for l in open(d + "/val.jsonl")]
    by = {}
    for r in tr:
        if r["task"] == "read": by[r.get("stratum")] = by.get(r.get("stratum"), 0) + 1
    h = lambda rows: hashlib.sha256("\n".join(sorted(r["id"] for r in rows)).encode()).hexdigest()
    files = lambda rows: len({r.get("file") for r in rows})
    return {"set": setname, "train_examples": len(tr), "train_read_pages": sum(by.values()), "train_extract_examples": len(tr) - sum(by.values()), "read_pages_by_stratum": by,
            "val_examples": len(va), "train_files": files(tr), "val_files": files(va), "train_ids_sha256": h(tr), "val_ids_sha256": h(va),
            "split": "by source file sha; every OCR-bench and docs-api-bench file excluded (verified at build)", "sources": ["EHRC/EHBR scanned records, Opus/Sonnet teacher transcriptions"] +
            (["Max-lane teacher pages (charts, handwriting, Kannada)"] if setname == "v3" else []), "licences": {k: LICENCES[k] for k in ["EHRC/EHBR scanned records, Opus/Sonnet teacher transcriptions"]}}
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("name"); ap.add_argument("--dir"); ap.add_argument("--no-upload", action="store_true"); a = ap.parse_args()
    key, ver = a.name.rsplit("-", 1); rnd = int(ver[1:]); setname = "v" + ver[1:]
    d = a.dir or f"/tmp/claude-1000/s/071566005147/scratchpad/ad2/{a.name}"
    files = {os.path.relpath(p, d): {"sha256": sha(p), "bytes": os.path.getsize(p)} for p in sorted(glob.glob(d + "/**/*", recursive=True)) if os.path.isfile(p)}
    cfg = json.load(open(d + "/adapter_config.json")); bid, rev = BASE[key]
    commit = subprocess.run(["git", "-C", WT, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    man = {"name": a.name, "round": rnd, "variant": key, "created": time.strftime("%Y-%m-%d"), "base_model": bid, "base_revision": rev, "adapter_files": files,
           "lora": {"r": cfg.get("r"), "alpha": cfg.get("lora_alpha"), "dropout": cfg.get("lora_dropout"), "target_modules": cfg.get("target_modules")},
           "hyperparameters": {"epochs": EPOCHS[a.name], "lr": {"26b-v4": 5e-5, "26b-r5": "7e-5 (steps 1-1100) then 2e-5 (563 steps)", "26b-r6": 7e-5, "26b-r7": "3e-5 (init ft/26b-r6; 3 legs: to step 985 cancelled, resumed from step 900/1000 checkpoints; optimizer state restarts at resume)"}.get(a.name, 1e-4), "schedule": "cosine", "grad_accum": 16, "batch": 1, "max_len": 5000, "loss": "assistant tokens only", "gpu": "H100 (26B: gradient checkpointing)", "nan_guard": True},
           "data_card": data_card(setname), "bench_vs_sonnet_opus": bench(a.name), "modal_app": "mrd-medgemma-train (train_lora.py)", "git_commit": commit, "branch": "medgemma-mrd-build",
           "r2_path": f"{REMOTE}/{rnd}-{key}/"}
    json.dump(man, open(d + "/manifest.json", "w"), indent=1, ensure_ascii=False)
    if a.no_upload: return
    dst = f"{REMOTE}/{rnd}-{key}/"
    subprocess.run(RCLONE + ["copy", "--checksum", d, dst], check=True)
    r = subprocess.run(RCLONE + ["check", "--one-way", d, dst], capture_output=True, text=True); print(a.name, "->", dst, "check rc", r.returncode, r.stderr[-150:])
    print(subprocess.run(RCLONE + ["size", dst], capture_output=True, text=True).stdout.strip())
main()
