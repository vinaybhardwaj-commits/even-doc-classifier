import csv, json, re, os, collections
tax = list(csv.DictReader(open(os.path.expanduser("~/mrd/kit/doc_type_taxonomy.csv"))))
def norm(s):
    s = s.upper()
    s = re.sub(r"\.PDF$", "", s)
    s = re.sub(r"[_\-\.]+", " ", s)
    s = re.sub(r"\(\d+\)", " ", s)
    s = re.sub(r"\b\d+\b", " ", s)      # drop page-set numbers
    s = re.sub(r"(\D)\d+$", r"\1", s.strip())  # CONSENT FORM1 -> CONSENT FORM
    return re.sub(r"\s+", " ", s).strip()
variants = {}
for t in tax:
    vs = [v.strip() for v in t["vendor_variants_and_typos"].split("|")] + [t["canonical_code"].replace("_"," "), t["display_name"]]
    for v in vs:
        if v and "imageNNNN" not in v: variants[norm(v)] = t["canonical_code"]

_UH = re.compile(r"^(?:(UHID)[ _-]*)?(\d{3,7})(?!\d)(?:[ _-]+.*)?$", re.I)
def uhid(segs):
    """Patient UHID from the first patient-folder segment: 'UHID 9811', '24763', '23984_119_', '9811-i'.
    Never dates (dd-mm-yyyy), 4-digit years 2025/2026, IP/ER admission numbers, or bare 3-digit numbers."""
    for seg in segs:
        m = _UH.match(seg.strip())
        if not m: continue
        d = m.group(2)
        if not m.group(1) and len(d) < 4: continue
        if len(d) == 4 and d in ("2024", "2025", "2026"): continue
        return d
    return None
rows = [json.loads(l) for l in open(os.path.expanduser("~/mrd/manifest.jsonl"))]
out = []; unl = collections.Counter(); lab = collections.Counter()
for r in rows:
    if r.get("status") not in ("uploaded","exists"): continue
    rel = r["rel"]; parts = rel.split("/"); fn = parts[-1]
    if not fn.lower().endswith(".pdf"): continue
    n = norm(fn)
    label = variants.get(n)
    if not label and re.fullmatch(r"IMAGE ?", n) or re.fullmatch(r"(?i)image\d+\.pdf", fn): label = "MRD_SCANNED_PAGE"
    if not label:
        # longest variant contained in name
        best = max((v for v in variants if v and v in n), key=len, default=None)
        label = variants[best] if best and len(best) >= 4 else None
    area = parts[1] if len(parts) > 2 else parts[0]
    g = uhid(parts[2:-1])
    out.append({"sha256": r["sha256"], "object": r["object"], "label": label or "UNMATCHED", "area": area, "group": g or "?", "size": r["size"]})
    (lab if label else unl)[label or n] += 1
with open(os.path.expanduser("~/mrd/dataset/labels.jsonl"), "w") as f:
    for o in out: f.write(json.dumps(o) + "\n")
print("pdfs", len(out)); print("unmatched files", sum(unl.values()), "distinct names", len(unl)); print("top unmatched", unl.most_common(15))
print("labels", len(lab)); print(lab.most_common(80))
