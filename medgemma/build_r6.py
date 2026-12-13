"""Round 6 label join (from build_r5): one record per page with labels for the multi-task page model (schema medgemma/schema/page_v1.json).
Missing labels are simply absent from `labels` (the trainer masks them). python medgemma/build_r5.py  -> ~/rcr/medgemma/r5/{labels.jsonl,render_list.txt,summary.json}"""
import os, sys, json, glob, re, csv, random, collections
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from classifier.readextract import schemas as rs, router
R = os.path.expanduser("~/rcr"); OUT = R + "/medgemma/r6"; os.makedirs(OUT, exist_ok=True)
sha = lambda i: i.rsplit("_", 1)[0]
def J(p):
    for l in open(p, errors="ignore"):
        l = l.strip()
        if l.startswith("{"):
            try: yield json.loads(l)
            except Exception: pass
pid = lambda s, p0: f"{s}_{int(p0):04d}"
cat = {r["form_code"]: r for r in csv.DictReader(open(R + "/form_catalogue.csv"))}
# ---- form / blank / title
form, dec, blank, title, src = {}, {}, {}, {}, {}
for r in J(R + "/run-ehrc-v6/resolve/pages.jsonl"):
    i = pid(r["sha256"], int(r["page"]) - 1); form[i] = r["form_code"]; dec[i] = r.get("decided_by"); blank[i] = str(r.get("blank")) == "True"; src[i] = "ehrc"
for r in J(R + "/xl/final_labels_v5.jsonl"):
    i = pid(r["sha256"], int(r["page"]) - 1)
    if i not in form: form[i] = r["form_code"]; dec[i] = r.get("source"); blank[i] = str(r.get("blank")) == "True"; src[i] = "ehrc"
ehbr_pages = {}
for f in glob.glob(R + "/ehbr/*/titles.jsonl"):
    for r in J(f):
        if r.get("form_code"):
            form.setdefault(r["id"], r["form_code"]); src.setdefault(r["id"], "ehbr"); dec.setdefault(r["id"], "title")
            if r.get("printed_title"): title[r["id"]] = r["printed_title"]
for f in glob.glob(R + "/gemini_titles*.jsonl"):
    for r in J(f):
        if r.get("printed_title") and r["id"] not in title: title[r["id"]] = r["printed_title"]
UNSURE_DEC = {"title_rule_v1.2_ambiguous", "opus_vote"}     # low-agreement decisions -> train UNSURE
# ---- teacher rows (transcription + fields + page identity)
trans, fields, ident = {}, {}, {}
RANK = {}; LSRC = {}; IDREADS = collections.defaultdict(list)   # page -> rank/source of the kept transcription; every independent identity read of the page
def eng_rank(e):
    e = (e or "").lower(); return 3 if "opus" in e else (2 if "bedrock" in e else 1)
def offer(i, tx, cls, rank, src):
    """keep the highest-ranked read of a page (Opus > Bedrock Sonnet > other); ties keep the earlier one"""
    if i in RANK and RANK[i] >= rank: return False
    trans[i] = (tx, cls); RANK[i] = rank; LSRC[i] = src; return True
for r in J(R + "/rx/rx.jsonl"):
    if r.get("kind") == "read" and r.get("text"): offer(r["id"], r["text"], r.get("cls"), eng_rank(r.get("engine")), "rx:" + str(r.get("engine")))
    elif r.get("kind") == "extract" and len(r.get("page_ids", [])) == 1 and "_p" not in r["page_ids"][0]:
        i = r["page_ids"][0]; fields[i] = (r["cls"], {k: v["value"] for k, v in r["fields"].items()}); ident[i] = {k: v["value"] for k, v in r["identity"].items()}; IDREADS[i].append(("rx", dict(ident[i])))
meta = json.load(open(R + "/teach/backlog_meta.json")) if os.path.exists(R + "/teach/backlog_meta.json") else {}
for f in sorted(glob.glob(R + "/teach/out_*.jsonl")):
    for r in J(f):
        i = r.get("page_id", ""); tx = r.get("transcription")
        if not tx or re.search(r"_s\d$", i): continue
        cls = router.resolve_class(form[i]) if i in form else "OTHER"; rk = eng_rank(r.get("engine"))
        kept = offer(i, tx, cls, rk, f"{os.path.basename(f)}:{r.get('engine')}")
        if isinstance(r.get("identity"), dict) and isinstance(r.get("fields"), dict) and cls in rs.CLASS_FIELDS:
            n = rs.normalize(cls, {"identity": r["identity"], "fields": r["fields"]}); IDREADS[i].append((os.path.basename(f), dict(n["identity"])))
            if kept or i not in fields: fields[i] = (cls, n["fields"]); ident[i] = n["identity"]
# ---- file-level identity (page 0 only) and EHBR page-level identity
fid = {}
for p in ["id_out_0", "id_out_1", "id2_out_0", "id2_out_1", "id3_out_0", "id3_out_1"]:
    for r in J(f"{R}/{p}.jsonl"): fid[r["sha256"]] = r
for r in J(R + "/run-ehrc-v6/identity/identity.jsonl"): fid[r["sha256"]] = r
for r in J(R + "/run-ehbr/link-altius/identity_all.jsonl"):
    fid[r["sha256"]] = r
    for p in (r.get("pages") or []):
        if isinstance(p, dict) and p.get("page") is not None: ehbr_pages[pid(r["sha256"], int(p["page"]) - 1)] = p
def to_identity(d):
    if not d: return None
    s = (d.get("age_sex") or ""); m = re.search(r"(\d{1,3})", s); sex = "M" if re.search(r"\b(male|m)\b", s, re.I) and not re.search(r"female", s, re.I) else ("F" if re.search(r"female|\bf\b", s, re.I) else None)
    h = (d.get("hospital") or "").lower(); issuer = "even" if ("even" in h or "altius" in h) else (None if not h else "other")
    o = {"patient_name": d.get("patient_name") or None, "uhid": d.get("uhid") or None, "ip_no": d.get("ip_number") or d.get("ip_no") or None,
         "age_years": int(m.group(1)) if m and int(m.group(1)) < 120 else None, "sex": sex, "dates": [d["document_date"]] if d.get("document_date") else None, "issuer": issuer}
    return o if any(v for v in o.values()) else None
rel = {}
for r in J(R + "/adj/issuer.jsonl"):
    for p in r.get("pages", []):
        if p.get("page") is not None and "is_relative_or_attender_name" in p: rel[pid(r["sha256"], int(p["page"]) - 1)] = bool(p["is_relative_or_attender_name"])
# ---- exclusions
keys = json.load(open(R + "/medgemma/r4/blind_keys_r5.json")); excl = {sha(i) for i in keys["ehrc_key2"] + keys["ehbr_key"]}
excl |= {sha(i) for i in open(R + "/key_ids.txt").read().split()} | set(json.load(open(R + "/medgemma/r4/holdout_kn.json"))["files"])
def _walk(o):
    if isinstance(o, str) and len(o) > 64 and o[64:65] == "_": excl.add(sha(o))
    elif isinstance(o, dict): [_walk(v) for v in o.values()]; [_walk(k) for k in o]
    elif isinstance(o, list): [_walk(v) for v in o]
for fn in ["ocr_bakeoff/sample.json", "bench/sample.json"]: _walk(json.load(open(R + "/" + fn)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from cycle import exclusion as XL
XLIST = XL.load(R); excl |= XLIST.files   # single exclusion list (cycle/exclusion.py): every blind/eval page + its file
sel_pool = [i for i in form if sha(i) not in excl and not XLIST.hit(i)]
# ---- build records
# ---- identity abstention (round 6): a field is trained as an explicit null when the page's independent reads disagree or the value is malformed.
# page 0 also compares against the linker's file-level identity. Sources: every teacher read of the page (IDREADS), the EHBR page-level identity, fid (page 0).
from rapidfuzz import fuzz
shape = lambda u: re.sub(r"[A-Za-z]", "a", re.sub(r"\d", "9", str(u).strip()))
_SH = collections.Counter(shape(r["uhid"]) for p in (R + "/run-ehrc-v6/identity/identity.jsonl", R + "/run-ehbr/link-altius/identity_all.jsonl") for r in J(p) if r.get("uhid"))
SHAPE_OK = {k for k, c in _SH.items() if c >= 20}     # data-driven: a UHID shape is trusted if the linker confirmed it >= 20 times (EHRC + EHBR); anything else is a malformed read
nrm = lambda v: re.sub(r"[^a-z0-9]", "", str(v or "").lower())
def uncertain_fields(i, idn):
    srcs = [d for _, d in IDREADS.get(i, [])] + ([ehbr_pages[i]] if i in ehbr_pages else []) + ([fid[sha(i)]] if i.endswith("_0000") and sha(i) in fid else [])
    bad = set()
    for fk, out in (("uhid", "uhid"), ("ip_number", "ip_no"), ("patient_name", "patient_name")):
        vals = []
        for d in srcs:
            v = d.get(fk) or (d.get("ip_no") if fk == "ip_number" else None)
            if v and nrm(v): vals.append(str(v))
        if len({nrm(v) for v in vals}) > 1:
            if fk != "patient_name" or any(fuzz.token_set_ratio(a, b) < 85 for a in vals for b in vals): bad.add(out)
    u = idn.get("uhid")
    if u and shape(u) not in SHAPE_OK: bad.add("uhid")
    return bad
UNC = collections.Counter()
labels = {}
for i in sel_pool:
    L = {"form_code": "UNSURE" if dec.get(i) in UNSURE_DEC else form[i]}
    if i in blank: L["blank"] = blank[i]
    if i in title: L["title_text"] = title[i]
    if i in trans: L["transcription"] = trans[i][0]
    if i in fields: L["fields"] = fields[i][1]; L["fields_cls"] = fields[i][0]
    idn = to_identity(ident.get(i)) or to_identity(ehbr_pages.get(i)) or (to_identity(fid.get(sha(i))) if i.endswith("_0000") else None)
    if idn:
        for fld in uncertain_fields(i, idn):
            if idn.get(fld) is not None: UNC[fld] += 1
            idn[fld] = None            # explicit null, trained (key present) -- distinct from a missing label, which the trainer masks
        L["identity"] = idn
    if i in LSRC: L["label_source"] = LSRC[i]
    if i in rel: L.setdefault("identity", {})["relationship_marker"] = rel[i]
    labels[i] = L
have_t = [i for i in labels if "transcription" in labels[i]]; blanks = [i for i in labels if labels[i].get("blank")]
HT = set(have_t); rnd = random.Random(6); CAP = int(os.environ.get("R6_CAP", "1200")); CAP_NOTRANS = 150; by = collections.defaultdict(list)
for i in labels: by[labels[i]["form_code"]].append(i)
chosen = {i for i in labels if "fields" in labels[i]} | set(blanks) | {i for i in labels if labels[i]["form_code"] == "UNSURE"}
for c, v in by.items():
    rnd.shuffle(v)
    cur = [i for i in v if i in chosen]
    for i in [x for x in v if x in HT and x not in chosen][:max(0, CAP - len(cur))]: chosen.add(i)       # every page with a read, up to CAP per form code
    cur = [i for i in v if i in chosen]; need = max(0, CAP_NOTRANS - len(cur))
    for i in [x for x in v if x not in chosen][:need]: chosen.add(i)
assert not [i for i in chosen if sha(i) in excl], "selected a page from an excluded (bench / blind-key / kn100) file"
XL.assert_clean(chosen, XLIST, "round 6 training set")
files = sorted({sha(i) for i in chosen}); rnd.shuffle(files); val_files = set(files[:150])
with open(OUT + "/labels.jsonl", "w") as f:
    for i in sorted(chosen): f.write(json.dumps(dict(id=i, split="val" if sha(i) in val_files else "train", source=src.get(i), labels=labels[i]), ensure_ascii=False) + "\n")
open(OUT + "/render_list.txt", "w").write("\n".join(sorted(chosen)) + "\n")
n = lambda k: sum(k in labels[i] for i in chosen)
FUN = dict(form_labelled_pages=len(form), pages_in_excluded_files=sum(sha(i) in excl for i in form), eligible=len(sel_pool), eligible_with_transcription=len(HT), eligible_with_fields=len(fields),
           selected=len(chosen), dropped_by_cap=len(sel_pool) - len(chosen), cap=CAP, selected_by_label_source=dict(collections.Counter((labels[i].get("label_source") or "none").split(":")[0] + ":" + str(RANK.get(i, 0)) for i in chosen)),
           identity_nulled_uncertain=dict(UNC), codes_over_cap=sum(len(v) > CAP for v in by.values()))
json.dump(FUN, open(OUT + "/funnel.json", "w"), indent=1); print("FUNNEL", json.dumps(FUN))
S = dict(pages=len(chosen), val_files=len(val_files), ehrc=sum(src.get(i) == "ehrc" for i in chosen), ehbr=sum(src.get(i) == "ehbr" for i in chosen), form_code=n("form_code"), unsure=sum(labels[i]["form_code"] == "UNSURE" for i in chosen),
         blank_labelled=n("blank"), blank_true=sum(bool(labels[i].get("blank")) for i in chosen), title_text=n("title_text"), transcription=n("transcription"), fields=n("fields"), identity=n("identity"),
         relationship_marker=sum("relationship_marker" in labels[i].get("identity", {}) for i in chosen), files=len(files), excluded_files=len(excl), form_codes=len({labels[i]["form_code"] for i in chosen}))
json.dump(S, open(OUT + "/summary.json", "w"), indent=1); print(json.dumps(S))
