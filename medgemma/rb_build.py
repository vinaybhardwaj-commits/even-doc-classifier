"""Reader B set builder (printed forms, outside reports, chart tables, handwriting) -> ~/rcr/readerB/set/{train.jsonl,val.jsonl,manifest.json}; images -> ~/rcr/readerB/imgs (new) or ../../r11/imgs, ../../r12/imgs ... (already on the volume).
  python medgemma/rb_build.py render      # render every selected page that has no image yet (gcloud + fitz, 1600 px long side)
  python medgemma/rb_build.py build       # assemble rows (needs rb_labels.py build, and the table labels in tbl/sonnet.jsonl)
Row sources: opus-hw / hw (handwritten Opus or 2-reader-agree reads), printed, outside, table (Opus, 2-reader agree, or Sonnet blind table read), replay (Reader A set: Kannada R12 + page-model rows).
Guards: cycle.exclusion on the final rows (hard); R11 hw-own-holdout files (sha[:8]%10==0), R12 own holdout files and the 300 hw-own-holdout page ids removed; degenerate reads dropped; single-cheap-model reads never used (Sonnet table labels are the explicit, capped exception for tables).
Replay share is ~18% of the final set."""
import os, sys, json, re, random, hashlib, collections, subprocess, threading
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rb_labels as L
from classifier.ocr.engines import TRANSCRIBE_PROMPT
from cycle import exclusion as X
R = L.R; O = L.O; SET = f"{O}/set"; IM = f"{O}/imgs"; os.makedirs(SET, exist_ok=True); os.makedirs(IM, exist_ok=True)
rnd = random.Random(2026)
CAP_PRINTED_PER_FORM = 350
CAP_HW = 11000   # cost: ~1.7 s/row on H100 (smoke 1,227 tok/s); keeps the one-epoch round inside the USD 70 cap. Opus reads first, then 2-reader agree.
def J(p): return [json.loads(l) for l in open(p)]
def degenerate(t):
    Ls = [l.strip() for l in t.split("\n") if l.strip()]
    if len(Ls) > 12 and len(set(Ls)) < 0.5 * len(Ls): return True
    return len(re.findall(r"\[illegible\]", t)) > 0.25 * max(1, len(t.split()))
def hold():
    import rb_p1
    files = {r["file"] for r in J(f"{R}/medgemma/r12/own_holdout.jsonl")} | {r["file"] for r in J(f"{R}/r11/set/holdout.jsonl")}
    ids = {r["id"] for r in rb_p1.holdout300()}
    return files, ids
def selected():
    labs = J(f"{O}/labels.jsonl"); hf, hids = hold(); drop = collections.Counter(); by = collections.defaultdict(list)
    for r in labs:
        f = L.sha(r["id"])
        if f in hf or r["id"] in hids or int(f[:8], 16) % 10 == 0: drop["holdout_file"] += 1; continue
        t = r["text"].strip()
        if not (40 <= len(t) <= 9000) or degenerate(t): drop["degenerate_or_length"] += 1; continue
        by[r["type"]].append(r)
    out = []
    for t, v in by.items():
        if t == "printed_filled":   # cap per form code so consents/IDs do not drown filled forms and discharge summaries
            g = collections.defaultdict(list)
            for r in v: g[r["form"]].append(r)
            v2 = []
            for k, x in g.items(): rnd.shuffle(x); v2 += x[:CAP_PRINTED_PER_FORM]
            drop["printed_form_cap"] += len(v) - len(v2); v = v2
        if t == "handwritten" and len(v) > CAP_HW:
            rnd.shuffle(v); v.sort(key=lambda r: r["why"] != "opus"); drop["hw_cap"] += len(v) - CAP_HW; v = v[:CAP_HW]
        out += v
    return out, drop
def render_all():
    import tbl_render
def main_render():
    import fitz
    from PIL import Image
    from concurrent.futures import ThreadPoolExecutor
    rows, _ = selected(); have11 = set(os.listdir(f"{R}/r11/set/imgs")); idx = json.load(open(f"{R}/teach/obj_index.json")); byf = collections.defaultdict(list)
    for r in rows:
        if f"{r['id']}.jpg" in have11 or os.path.exists(f"{IM}/{r['id']}.jpg"): continue
        byf[L.sha(r["id"])].append(r["id"])
    print("files to render", len(byf), "pages", sum(map(len, byf.values())), flush=True); done = [0]
    def one(item):
        s, ids = item; pdf = f"/tmp/bcw/rb_{s[:14]}.pdf"
        try:
            subprocess.run(["/home/eta/google-cloud-sdk/bin/gcloud", "storage", "cp", "-q", f"gs://clinical-infra-mrd-drive-mirror/{idx[s]}", pdf], capture_output=True, check=True, env=dict(os.environ, CLOUDSDK_AUTH_ACCESS_TOKEN_FILE=os.path.expanduser("~/.gc_tok")))
            d = fitz.open(pdf)
            for i in ids:
                p = d[int(i.rsplit("_", 1)[1])]; w = max((x[2] for x in p.get_images()), default=0); z = min(3.0, max(1.0, (w / p.rect.width) if w else 150 / 72)); pm = p.get_pixmap(matrix=fitz.Matrix(z, z))
                im = Image.frombytes("RGB", (pm.width, pm.height), pm.samples); im.thumbnail((1600, 1600)); im.save(f"{IM}/{i}.jpg", "JPEG", quality=88)
        except Exception as e: print("fail", s[:8], str(e)[:80], flush=True)
        finally:
            if os.path.exists(pdf): os.remove(pdf)
        done[0] += 1
        if done[0] % 100 == 0: print("files", done[0], "/", len(byf), flush=True)
    with ThreadPoolExecutor(8) as ex: list(ex.map(one, list(byf.items())))
    print("render done")
def row(i, form, text, src, typ):
    img = f"../../r11/imgs/{i}.jpg" if os.path.exists(f"{R}/r11/set/imgs/{i}.jpg") else f"{i}.jpg"
    return dict(image=img, id=i, file=L.sha(i), system=TRANSCRIBE_PROMPT, user="Process this page.", target=text.strip(), source=src, stratum=form, ptype=typ)
def main_build(replay_share=0.18):
    ex = X.load(); rows, drop = selected(); out = []; tbl_have = set()
    for r in rows:
        if not (os.path.exists(f"{IM}/{r['id']}.jpg") or os.path.exists(f"{R}/r11/set/imgs/{r['id']}.jpg")): drop["no_image"] += 1; continue
        out.append(row(r["id"], r["form"], r["text"], {"handwritten": "hw", "printed_filled": "printed", "outside_reports": "outside", "tables": "table"}[r["type"]], r["type"])); tbl_have.add(r["id"])
    sp = f"{O}/tbl/sonnet.jsonl"; hf, hids = hold(); form = L.labels_forms(); n_sonnet = 0
    if os.path.exists(sp):
        for l in open(sp):
            r = json.loads(l)
            if "text" not in r or r["id"] in tbl_have or r.get("finish") not in ("end_turn", None) or not os.path.exists(f"{IM}/{r['id']}.jpg"): continue
            t = r["text"].strip()
            if not (40 <= len(t) <= 9000) or degenerate(t) or L.sha(r["id"]) in hf: drop["table_label_rejected"] += 1; continue
            out.append(row(r["id"], form.get(r["id"]), t, "table_sonnet", "tables")); n_sonnet += 1
    core = len(out); A = J(f"{R}/readerA/train.jsonl"); rep = [r for r in A if r["source"] in ("own_kn", "kn", "replay_ehrc", "replay_ehbr", "replay_v3x", "own_prev", "ehrc", "ehbr", "mozhi", "nayana", "mozhi_crop", "synth")]
    k_total = int(core * replay_share / (1 - replay_share)); by = collections.defaultdict(list)
    for r in rep: by[r["source"]].append(r)
    quota = dict(own_kn=0.45, kn=0.04, replay_ehrc=0.17, replay_ehbr=0.06, replay_v3x=0.05, own_prev=0.02, ehrc=0.06, ehbr=0.03, mozhi=0.04, nayana=0.03, mozhi_crop=0.02, synth=0.03)
    taken = []
    for s, q in quota.items(): v = by[s][:]; rnd.shuffle(v); taken += v[:int(k_total * q)]
    for r in taken: r["ptype"] = "replay"
    out += taken
    ids = {r["id"] for r in out}; drop["replay_rows"] = len(taken)
    X.assert_clean(out, ex, "reader B set")
    files = sorted({r["file"] for r in out if r["ptype"] in ("printed_filled", "outside_reports", "tables")}); rnd.shuffle(files); vf = set(files[:260])   # ~700 held-out rows: calibration of the per-type confidence threshold
    va = [r for r in out if r["file"] in vf]; tr = [r for r in out if r["file"] not in vf]; rnd.shuffle(tr)
    X.write_jsonl(f"{SET}/train.jsonl", tr, ex, "reader B train"); X.write_jsonl(f"{SET}/val.jsonl", va, ex, "reader B val")
    man = dict(train=len(tr), val=len(va), by_ptype=dict(collections.Counter(r["ptype"] for r in tr)), by_source=dict(collections.Counter(r["source"] for r in tr)), table_sonnet_labels=n_sonnet, dropped=dict(drop),
               replay_share=round(len(taken) / max(1, len(tr)), 3), exclusion_hits=0, train_files=len({r["file"] for r in tr}), ids_in_hw_holdout300=len({r["id"] for r in tr} & hids), files_in_holdout=len({r["file"] for r in tr} & hf),
               sha256_train=hashlib.sha256(open(f"{SET}/train.jsonl", "rb").read()).hexdigest())
    json.dump(man, open(f"{SET}/manifest.json", "w"), indent=1); print(json.dumps(man, indent=1))
if __name__ == "__main__": {"render": main_render, "build": main_build}[sys.argv[1]]()
