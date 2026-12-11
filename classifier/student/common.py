"""Shared helpers for the student page classifier (labels, splits, mapping). No patient data in this file."""
import csv, hashlib, json, os, random, collections
HOME = os.path.expanduser("~")
LAB_X = f"{HOME}/rcr/xl/final_labels_v5.jsonl"       # Shwetha pages, id <sha16>_p<page1>
LAB_R = f"{HOME}/rcr/final_labels.jsonl"             # RCR pages, id <sha>_<page0>
CATALOGUE = f"{HOME}/rcr/xl/form_catalogue.csv"
KEY_RCR = f"{HOME}/rcr/key_opus.jsonl"               # 200-page RCR Opus blind key
KEY_X = f"{HOME}/wt/mrd-gold2-oref/gold2.jsonl"      # 200-page Shwetha-side Opus blind key
DATA = f"{HOME}/rcr/student/data"
MIN_TRAIN = 20

def read_jsonl(p):
    with open(p) as f:
        for l in f:
            if l.strip(): yield json.loads(l)

def page_key(sha, page0): return f"{sha}_{page0:04d}"

def catalogue_family():
    return {r["form_code"]: r["family"] for r in csv.DictReader(open(CATALOGUE))}

def titled(decided_by):
    """Titled page = decided by the title rule (any version); everything else is untitled."""
    return str(decided_by).startswith("title_rule")

def split_files(shas, strat, blind_shas, seed=7, frac=(0.8, 0.1, 0.1)):
    """File-level split. shas: list of file ids; strat: sha -> stratum (form_code of the file's majority label);
    blind_shas: files forced into 'test_blind'. Returns sha -> 'train'|'val'|'test'|'test_blind'."""
    rnd = random.Random(seed); out = {s: "test_blind" for s in shas if s in blind_shas}
    by = collections.defaultdict(list)
    for s in sorted(shas):
        if s not in out: by[strat[s]].append(s)
    for k in sorted(by):
        fs = by[k]; rnd.shuffle(fs); n = len(fs)
        nv = round(n * frac[1]); nt = round(n * frac[2])
        if n >= 3: nv, nt = max(nv, 1), max(nt, 1)
        for i, s in enumerate(fs): out[s] = "val" if i < nv else "test" if i < nv + nt else "train"
    return out

def class_maps(train_rows, fam_of):
    """form classes: forms with >= MIN_TRAIN train pages keep their code, rarer ones -> RARE_<family>. Returns (form_to_class, classes)."""
    cnt = collections.Counter(r["form_code"] for r in train_rows)
    f2c = {}
    for f in {r["form_code"] for r in train_rows} | set(fam_of):
        f2c[f] = f if cnt[f] >= MIN_TRAIN else f"RARE_{fam_of.get(f, 'OTHER')}"
    return f2c, sorted(set(f2c.values()))

def content_groups(file_hashes):
    """file_hashes: sha -> set(image hashes of its pages). Files sharing any page image are one group (union-find). Returns sha -> group id."""
    par = {s: s for s in file_hashes}
    def f(x):
        while par[x] != x: par[x] = par[par[x]]; x = par[x]
        return x
    owner = {}
    for s, hs in sorted(file_hashes.items()):
        for h in hs:
            if h in owner: par[f(s)] = f(owner[h])
            else: owner[h] = s
    return {s: f(s) for s in file_hashes}

def split_files_grouped(shas, strat, blind_shas, groups, seed=7, frac=(0.8, 0.1, 0.1)):
    """Like split_files but whole content groups move together; a group touching a blind file goes to test_blind."""
    bg = {groups[s] for s in blind_shas if s in groups}
    gsha = collections.defaultdict(list)
    for s in shas: gsha[groups[s]].append(s)
    gstrat = {g: strat[min(v)] for g, v in gsha.items()}
    sp = split_files(list(gsha), gstrat, bg, seed, frac)
    return {s: sp[groups[s]] for s in shas}
