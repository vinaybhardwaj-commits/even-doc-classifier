"""Verified labels (training plan, 14 Dec 2026). A label goes into training only when a source independent of the teacher models confirms it; every row records which source did.
Why: a student trained on Sonnet/Opus answers tops out at their mistakes. Labels confirmed by KX, the printed title or a reviewer can be better than either teacher, so the student can beat them.

Jobs and the sources that verify them
  form      title_rule   printed title matched the catalogue (pipeline decided_by title_rule*; 97.9% on titled pages)
            review       /review decision (later decision wins)
            continuation untitled page inside a document (segment doc_id) whose titled page the title rule decided, with no other titled page of a different form in that document
            title_masked a title_rule page with its title band blanked (built by mask_title_band); a verified label for the UNTITLED skill, which is where the classifier trails the panel
  blank     ink          page ink fraction <= INK_BLANK on the rendered image AND >= 2 blank votes; or a review BLANK decision
  identity  kx           uhid exists in KX and the KX name agrees with the page name; sex equal to KX; age within tolerance of KX age/DOB at the admission date;
                         ip number is a KX admission of that UHID; admission/discharge dates equal the KX dates of that admission. Each field verified on its own.
  terms     ddi / cdmss  medicine names resolve in the Even DDI vocabulary; lab test names resolve in the CDMSS lab definitions (vocab files, one name per line or jsonl {name, aliases})
  text      two_teacher  Opus and Sonnet transcriptions of the page agree (normalised CER <= TEXT_AGREE): label = Opus text; disagreements dropped unless a review correction exists (review)
Teacher-only labels (panel unanimous, Opus adjudicated, single reads) are NOT verified: dropped unless allow_teacher=True, then kept with verified_by=teacher so a round can be scored with and without them.
The answer-key exclusion list (cycle.exclusion) is enforced on every output: a blind page or any page of a file holding one raises LeakError and nothing is written.
No network, no model calls. Inputs are local jsonl/csv exports; outputs carry ids, labels and sources (page text only in the text job's output, which stays on the host).

usage: python -m cycle.verify form  --pipeline p.jsonl [..] [--review dir] [--segments s.jsonl] [--ink ink.jsonl] [--blank-runs v.jsonl ..] [--allow-teacher] --out verified_form.jsonl
       python -m cycle.verify read  --reads r.jsonl [..] --kx-registrations reg.csv --kx-admissions adm.csv [--ddi ddi.txt] [--labs labs.txt] [--review-corrections c.jsonl] --out verified_read.jsonl
       python -m cycle.verify mask  --verified verified_form.jsonl --img-dir DIR --out-dir DIR      (writes title-masked copies of title_rule pages)"""
import argparse, collections, csv, datetime, json, os, re, sys, unicodedata
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C, exclusion as XL
BLANK = "BLANK_OR_STRUCK_THROUGH"
INK_BLANK = 0.004        # fraction of dark pixels at or below which a rendered page counts as empty (checked against blank votes, never alone)
TEXT_AGREE = 0.02        # normalised character error between the two teacher reads at or below which the text is taken as verified
AGE_TOL = (2.0, 5.0)     # page age may be this many years below / above the KX age (registry age is a snapshot)
TITLE_BAND = 0.18        # top fraction of the page blanked when no title box is known

def _rows(path):
    if not path: return []
    if str(path).endswith(".csv"): return list(csv.DictReader(open(path, newline="", errors="ignore")))
    return list(C.J(path))
def _files(paths):
    out = []
    for p in paths or ():
        if os.path.isdir(p): out += [os.path.join(p, f) for f in sorted(os.listdir(p)) if f.endswith((".jsonl", ".csv"))]
        else: out.append(p)
    return out

# ---------------- normalisers (kept local so the cycle package has no dependency on the pipeline code) ----------------
def norm_uhid(s):
    s = re.sub(r"\s+", "", str(s or "")).upper().replace("UHID-", "UHID").replace("UHID:", "UHID")
    return s.strip(".:-") or None
def name_tokens(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(mr|mrs|ms|miss|dr|master|baby|b/o|bo|smt|sri|shri|kum)\b\.?", " ", s)
    return [t for t in re.findall(r"[a-z]+", s) if len(t) > 1]
def skel(t):
    """transliteration skeleton for Indian names: Laxmi/Lakshmi, Sreenivas/Srinivas, Venkatesh/Wenkatesh"""
    t = t.replace("ksh", "x").replace("ks", "x").replace("w", "v").replace("z", "j")
    t = re.sub(r"([bcdfgjklmnpqrstvxy])h", r"\1", t); t = t.replace("ee", "i").replace("oo", "u").replace("aa", "a").replace("ii", "i").replace("uu", "u")
    return re.sub(r"(.)\1+", r"\1", t)
def _close(a, b):
    if a == b or skel(a) == skel(b): return True
    a, b = skel(a), skel(b)
    if min(len(a), len(b)) >= 5 and (a.startswith(b[:5]) or b.startswith(a[:5])): return True
    return lev(a, b) <= (1 if max(len(a), len(b)) <= 6 else 2)
def names_agree(page, kx):
    """every page token (>= 2 letters) has a close KX token, and at least one token matches; initials-only pages never verify"""
    p, k = name_tokens(page), name_tokens(kx)
    if not p or not k: return False
    return all(any(_close(t, u) for u in k) for t in p)
def norm_sex(s):
    s = str(s or "").strip().lower()
    return "F" if s[:1] in ("f", "w") or s in ("female",) else ("M" if s[:1] == "m" else None)
def parse_age(s):
    m = re.search(r"(\d{1,3}(?:\.\d+)?)\s*(y|yr|yrs|year|years|m|mo|month|months|d|day|days)?", str(s or ""), re.I)
    if not m: return None
    v = float(m.group(1)); u = (m.group(2) or "y").lower()
    return v / 12 if u.startswith("mo") or u == "m" else (v / 365 if u.startswith("d") else v)
DATE_FMTS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y", "%d-%b-%Y", "%d %b %Y", "%d-%b-%y", "%d %B %Y", "%Y/%m/%d")
def parse_date(s):
    s = str(s or "").strip()
    if not s: return None
    m = re.match(r"(\d{4}-\d{2}-\d{2})[T ]", s)
    if m: s = m.group(1)
    for f in DATE_FMTS:
        try: return datetime.datetime.strptime(s, f).date()
        except ValueError: pass
    return None
def norm_ip(s): return re.sub(r"[^A-Z0-9]", "", str(s or "").upper()) or None
def lev(a, b):
    if a == b: return 0
    if len(a) < len(b): a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1): cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]
def norm_text(s): return re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(s or ""))).strip()
def cer(ref, hyp):
    r, h = norm_text(ref), norm_text(hyp)
    if not r: return 0.0 if not h else 1.0
    return lev(r, h) / len(r)

# ---------------- form + blank ----------------
TITLE = lambda d: str(d or "").startswith("title_rule")
TEACHER = lambda d: str(d or "").startswith(("panel", "opus", "sonnet"))
def review_decisions(paths):
    from cycle import harvest
    out = {}
    for f in _files(paths):
        for r in harvest.review_rows(f):
            if r["decision"] != "reject" and r.get("form_code"): out[r["id"]] = r["form_code"]     # rows come sorted by ts: later wins
    return out
def verify_form(pipeline_files, review=(), segments=None, ink=None, blank_run_files=(), allow_teacher=False, vocab=None, rcr=C.RCR, exclude_files=()):
    """-> (rows {id: {id, form_code, blank, title_text, verified_by, teacher_form, hospital}}, summary)"""
    from cycle import harvest
    vocab = set(vocab or C.codes()); X = XL.load(rcr, extra=tuple(exclude_files)); rej = collections.Counter(); pipe = {}
    for f in pipeline_files:
        for r in C.J(f):
            i = r.get("id") or r.get("page_id")
            if i: pipe[i] = r
    docs = collections.defaultdict(list)
    for r in (C.J(segments) if segments else ()):
        if r.get("id") and r.get("doc_id"): docs[r["doc_id"]].append(r["id"])
    for i, r in pipe.items():
        if r.get("doc_id"): docs[r["doc_id"]].append(i)
    inkv = {r["id"]: float(r["ink"]) for r in (C.J(ink) if ink else ()) if r.get("id") and r.get("ink") is not None}
    votes = harvest.blank_votes(blank_run_files)
    rev = review_decisions(review); out = {}
    def put(i, fc, by, r=None, blank=None):
        if X.hit(i): rej["excluded_blind_page_or_file"] += 1; return
        if fc not in vocab or fc == "UNSURE": rej["code_not_in_catalogue"] += 1; return
        r = r or pipe.get(i, {})
        out[i] = dict(id=i, form_code=fc, blank=(fc == BLANK) if blank is None else blank, title_text=r.get("title_text") if by in ("title_rule", "review") else None,
                      verified_by=by, teacher_form=pipe.get(i, {}).get("form_code"), hospital=r.get("hospital"))
    for i, r in pipe.items():
        fc = r.get("form_code")
        if TITLE(r.get("decided_by")) and fc:
            if r.get("blank") is True or fc == BLANK: rej["title_rule_blank_unverified"] += 1; continue     # a titled but unfilled form is BLANK in our ontology: only ink + >=2 votes may label it (below)
            put(i, fc, "title_rule", r, blank=False)
    for d, ids in docs.items():                                   # continuation: one titled form decides the document's untitled pages
        titled = {pipe[i]["form_code"] for i in ids if i in pipe and TITLE(pipe[i].get("decided_by")) and pipe[i].get("form_code") not in (None, BLANK)}
        if len(titled) != 1: rej["continuation_doc_not_single_titled_form"] += bool(titled); continue
        fc = next(iter(titled))
        for i in ids:
            if i in out or i not in pipe: continue
            if pipe[i].get("blank") is True: continue                    # blank pages are verified only by ink + votes
            put(i, fc, "continuation", pipe[i], blank=False)
    for i, (b, n) in votes.items():                               # blank: ink AND a majority of >= 2 voters
        if b >= 2 and b * 2 > n:
            if i in inkv and inkv[i] <= INK_BLANK: put(i, BLANK, "ink", pipe.get(i), blank=True)
            else: rej["blank_vote_without_ink_check" if i not in inkv else "blank_vote_ink_disagrees"] += 1
    for i, fc in rev.items(): put(i, fc, "review", pipe.get(i), blank=(fc == BLANK))   # reviewer beats everything
    if allow_teacher:
        for i, r in pipe.items():
            if i not in out and TEACHER(r.get("decided_by")) and r.get("form_code"): put(i, r["form_code"], "teacher", r)
    S = dict(verified=len(out), by_source=dict(collections.Counter(r["verified_by"] for r in out.values())), codes=len({r["form_code"] for r in out.values()}),
             disagree_with_teacher=dict(collections.Counter(r["verified_by"] for r in out.values() if r["teacher_form"] and r["teacher_form"] != r["form_code"])),
             blank_true=sum(r["blank"] is True for r in out.values()), rejected=dict(rej), pipeline_pages=len(pipe), allow_teacher=allow_teacher)
    if out: XL.assert_clean(list(out), X, "verified form labels")
    return out, S

def mask_title_band(img, box=None, band=TITLE_BAND):
    """PIL image -> copy with the printed title blanked (box = (x0, y0, x1, y1) in 0..1 page fractions when the title was located, else the top `band` of the page)"""
    from PIL import ImageDraw
    im = img.convert("RGB").copy(); W, H = im.size
    x0, y0, x1, y1 = box if box else (0.0, 0.0, 1.0, band)
    ImageDraw.Draw(im).rectangle([int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)], fill=(255, 255, 255)); return im
def ink_fraction(img, thresh=128):
    g = img.convert("L"); h = g.histogram(); n = sum(h)
    return sum(h[:thresh]) / n if n else 0.0
def masked_rows(verified, img_dir, out_dir, rcr=C.RCR):
    """title-masked copies of every title_rule page whose image exists -> rows with verified_by=title_masked and image=<out_dir>/<id>.jpg; title_text null (the title is gone)"""
    from PIL import Image
    X = XL.load(rcr); os.makedirs(out_dir, exist_ok=True); rows = []
    for r in verified:
        if r.get("verified_by") != "title_rule" or X.hit(r["id"]): continue
        src = os.path.join(img_dir, r["id"] + ".jpg")
        if not os.path.exists(src): continue
        mask_title_band(Image.open(src), r.get("title_box")).save(os.path.join(out_dir, r["id"] + ".jpg"), quality=90)
        rows.append(dict(r, verified_by="title_masked", title_text=None, image_variant="title_masked"))
    if rows: XL.assert_clean([r["id"] for r in rows], X, "title-masked rows")
    return rows

# ---------------- identity, terms, text ----------------
class KX:
    """registrations: uhid|kx_uhid, patient_name|name, gender|sex, age, dob|date_of_birth ; admissions: uhid, encounter_id|ipd_no|ip_number, admission_date_time, discharge_date_time"""
    def __init__(self, registrations=(), admissions=()):
        self.reg, self.adm = {}, collections.defaultdict(dict)
        for r in registrations:
            u = norm_uhid(r.get("uhid") or r.get("kx_uhid"))
            if u: self.reg[u] = dict(name=r.get("patient_name") or r.get("name") or r.get("full_name") or "", sex=norm_sex(r.get("gender") or r.get("sex")),
                                     age=parse_age(r.get("age")), dob=parse_date(r.get("dob") or r.get("date_of_birth")), asof=parse_date(r.get("registration_date") or r.get("created_at")))
        for r in admissions:
            u = norm_uhid(r.get("uhid") or r.get("kx_uhid")); ip = norm_ip(r.get("encounter_id") or r.get("ipd_no") or r.get("ip_number"))
            if u and ip: self.adm[u][ip] = dict(admit=parse_date(r.get("admission_date_time") or r.get("admission_date")), discharge=parse_date(r.get("discharge_date_time") or r.get("discharge_date")))
    @classmethod
    def from_files(cls, registrations, admissions): return cls(_rows(registrations), _rows(admissions))
def verify_identity(ident, kx):
    """page identity read {uhid, name, age, sex, ip_number, admission_date, discharge_date} -> {field: {value, verified_by|None, why}}; a field is verified only against KX"""
    out = {}; u = norm_uhid(ident.get("uhid")); reg = kx.reg.get(u) if u else None
    name_ok = bool(reg and names_agree(ident.get("name"), reg["name"]))
    out["uhid"] = dict(value=ident.get("uhid"), verified_by="kx" if name_ok else None, why=None if name_ok else ("uhid_not_in_kx" if u and not reg else ("name_disagrees" if reg else "no_uhid")))
    out["name"] = dict(value=ident.get("name"), verified_by="kx" if name_ok else None, why=None if name_ok else "uhid_unverified")
    if not name_ok:
        for k in ("age", "sex", "ip_number", "admission_date", "discharge_date"):
            if ident.get(k): out[k] = dict(value=ident.get(k), verified_by=None, why="uhid_unverified")
        return out
    s = norm_sex(ident.get("sex"))
    if ident.get("sex"): out["sex"] = dict(value=ident["sex"], verified_by="kx" if s and s == reg["sex"] else None, why=None if s and s == reg["sex"] else "sex_disagrees")
    ip = norm_ip(ident.get("ip_number")); adm = kx.adm.get(u, {}).get(ip) if ip else None
    if ident.get("ip_number"): out["ip_number"] = dict(value=ident["ip_number"], verified_by="kx" if adm else None, why=None if adm else "ip_not_a_kx_admission_of_uhid")
    for k, kk in (("admission_date", "admit"), ("discharge_date", "discharge")):
        if ident.get(k):
            d = parse_date(ident[k]); ok = bool(adm and d and adm.get(kk) == d)
            out[k] = dict(value=ident[k], verified_by="kx" if ok else None, why=None if ok else ("no_kx_admission" if not adm else "date_disagrees"))
    a = parse_age(ident.get("age"))
    if ident.get("age"):
        at = (adm or {}).get("admit"); exp = None
        if reg["dob"] and at: exp = (at - reg["dob"]).days / 365.25
        elif reg["age"] is not None: exp = reg["age"]
        ok = a is not None and exp is not None and -AGE_TOL[0] <= a - exp <= AGE_TOL[1] if not (reg["dob"] and at) else (a is not None and abs(a - exp) <= 1.0)
        out["age"] = dict(value=ident["age"], verified_by="kx" if ok else None, why=None if ok else "age_disagrees")
    return out
def load_vocab(path):
    """one name per line, or jsonl {name, aliases}; -> set of normalised names"""
    if not path: return None
    S = set()
    for l in open(path, errors="ignore"):
        l = l.strip()
        if not l: continue
        if l.startswith("{"):
            try: j = json.loads(l)
            except Exception: continue
            for n in [j.get("name") or j.get("generic") or j.get("test_name")] + list(j.get("aliases") or []):
                if n: S.add(term_key(n))
        else: S.add(term_key(l))
    return S
def term_key(s):
    s = re.sub(r"\b(tab|tabs|cap|caps|inj|syp|syr|susp|oint|drops?|neb|iv|im|po|sos|od|bd|tds|qid|hs|stat)\b\.?", " ", str(s or "").lower())
    s = re.sub(r"\d+(\.\d+)?\s*(mg|mcg|g|ml|iu|units?|%)", " ", s)
    return " ".join(re.findall(r"[a-z]+", s))
def verify_terms(names, vocab, by):
    """-> [{value, verified_by|None}]; a name verifies when its key (or its first word) is in the vocabulary"""
    if vocab is None: return [dict(value=n, verified_by=None, why="no_vocab") for n in names or ()]
    out = []
    for n in names or ():
        k = term_key(n); ok = bool(k) and (k in vocab or k.split(" ")[0] in vocab)
        out.append(dict(value=n, verified_by=by if ok else None, why=None if ok else "not_in_vocab"))
    return out
OPUS = re.compile(r"opus", re.I); SONNET = re.compile(r"sonnet", re.I)
def _terms(fields, keys):
    out = []
    for k in keys:
        v = (fields or {}).get(k)
        for x in (v if isinstance(v, list) else ([v] if v else [])):
            out.append(x.get("name") or x.get("drug") or x.get("test") if isinstance(x, dict) else x)
    return [x for x in out if x]
MED_KEYS = ("medicines", "medications", "drugs", "discharge_medications"); LAB_KEYS = ("labs", "lab_results", "investigations", "lab_values")
def norm_read_identity(idn):
    """teach-lane reads use patient_name / bare-digit uhid / age_sex; map them to the keys verify_identity expects (no value is invented)"""
    idn = dict(idn or {})
    if idn.get("patient_name") and not idn.get("name"): idn["name"] = idn["patient_name"]
    u = str(idn.get("uhid") or "").strip()
    if re.fullmatch(r"\d{3,8}", u): idn["uhid"] = "UHID" + u
    a = str(idn.get("age_sex") or "")
    if a and not idn.get("sex"):
        m = re.search(r"\b(male|female|m|f)\b", a, re.I)
        if m: idn["sex"] = "Female" if m.group(1).lower().startswith("f") else "Male"
    for k in ("patient_name", "age_sex", "hospital", "document_date"): idn.pop(k, None)
    return idn

def verify_reads(read_files, kx, ddi=None, labs=None, correction_files=(), rcr=C.RCR, exclude_files=()):
    """reads {id, engine|model, transcription|text, fields, identity} (Opus and/or Sonnet per page) -> per page verified identity fields, terms and text"""
    X = XL.load(rcr, extra=tuple(exclude_files)); by = collections.defaultdict(dict); rej = collections.Counter()
    for f in read_files:
        for r in C.J(f):
            i = r.get("id") or r.get("page_id"); eng = str(r.get("engine") or r.get("model") or "")
            if not i: continue
            if X.hit(r if r.get("sha256") else i): rej["excluded_blind_page_or_file"] += 1; continue
            t = "opus" if OPUS.search(eng) else ("sonnet" if SONNET.search(eng) else None)
            if t: by[i][t] = r
            else: rej["other_engine"] += 1
    corr = {}
    for f in correction_files or ():
        for r in C.J(f):
            i = r.get("id") or r.get("page_id")
            if i and not X.hit(i): corr[i] = r
    out = {}; S = collections.Counter(); beat = collections.Counter()
    for i in sorted(set(by) | set(corr)):
        o, s = by[i].get("opus"), by[i].get("sonnet"); row = dict(id=i, identity={}, medicines=[], labs=[], text=None, text_verified_by=None)
        ident = {}
        for t, r in (("opus", o), ("sonnet", s)):
            ri = norm_read_identity((r or {}).get("identity"))
            for k, v in ri.items():
                if v in (None, ""): continue
                vv = verify_identity({k: v, "uhid": ri.get("uhid"), "name": ri.get("name"), "ip_number": ri.get("ip_number")}, kx).get(k, {})
                cur = ident.get(k)
                if vv.get("verified_by") and not (cur and cur.get("verified_by")): ident[k] = dict(vv, read_by=t)
                elif cur is None: ident[k] = dict(vv, read_by=t)
            # where one teacher is verified and the other read a different value, the student label beats that teacher
        for k, v in ident.items():
            if not v.get("verified_by"): continue
            S["identity_verified:" + k] += 1
            for t, r in (("opus", o), ("sonnet", s)):
                tv = ((r or {}).get("identity") or {}).get(k)
                if tv not in (None, "") and norm_text(str(tv)).lower() != norm_text(str(v["value"])).lower(): beat[f"{k}:beats_{t}"] += 1
        row["identity"] = {k: v for k, v in ident.items() if v.get("verified_by")}
        src = o or s or {}
        row["medicines"] = [x for x in verify_terms(_terms(src.get("fields"), MED_KEYS), ddi, "ddi") if x["verified_by"]]
        row["labs"] = [x for x in verify_terms(_terms(src.get("fields"), LAB_KEYS), labs, "cdmss") if x["verified_by"]]
        S["medicines_verified"] += len(row["medicines"]); S["labs_verified"] += len(row["labs"])
        if i in corr and (corr[i].get("transcription") or corr[i].get("text")):
            row["text"] = corr[i].get("transcription") or corr[i].get("text"); row["text_verified_by"] = "review"
        elif o and s and (o.get("transcription") or o.get("text")) and (s.get("transcription") or s.get("text")):
            e = cer(o.get("transcription") or o.get("text"), s.get("transcription") or s.get("text")); row["text_cer_between_teachers"] = round(e, 4)
            if e <= TEXT_AGREE: row["text"] = o.get("transcription") or o.get("text"); row["text_verified_by"] = "two_teacher"
            else: S["text_teachers_disagree_dropped"] += 1
        elif o or s: S["text_single_read_dropped"] += 1
        if row["text_verified_by"]: S["text_verified:" + row["text_verified_by"]] += 1
        if row["identity"] or row["medicines"] or row["labs"] or row["text"]: out[i] = row
    if out: XL.assert_clean(list(out), X, "verified read labels")
    return out, dict(pages=len(out), counts=dict(S), verified_beats_teacher=dict(beat), rejected=dict(rej))

def compare_to_key(verified, key, job="form"):
    """verified labels vs a teacher answer key {id: label} on the SAME pages (pages of the key are never trained on; this only measures). -> {pages, agree, disagree, by_source}"""
    S = collections.Counter(); ex = []
    for i, v in verified.items():
        if i not in key: continue
        a = v["form_code"] if job == "form" else v
        S["pages"] += 1; S["agree" if key[i] == a else "disagree"] += 1; S[f"{v.get('verified_by')}:{'agree' if key[i] == a else 'disagree'}"] += 1
        if key[i] != a and len(ex) < 50: ex.append(dict(id=i, verified=a, key=key[i], verified_by=v.get("verified_by")))
    return dict(S), ex

def cls_set(verified, masked=(), img_dir="r6/imgs", masked_img_dir="r8/masked", rcr=C.RCR, vocab=None, **kw):
    """round-8 classifier set from verified form labels: build_cls_set on the verified rows (trust = verified_by), then the title-masked rows added under the SAME file split
    (a masked copy never sits in val while its original is in train). Masked rows are capped per code like the rest."""
    from cycle import build_cls_set as B
    tr, va, S = B.build([dict(r, trust=r["verified_by"]) for r in verified], img_dir=img_dir, rcr=rcr, vocab=vocab, **kw)
    vf = {r["file"] for r in va}
    if masked:
        mtr, mva, MS = B.build([dict(r, trust="title_masked") for r in masked], img_dir=masked_img_dir, rcr=rcr, vocab=vocab, val_files=0.0, **kw)
        for r in mtr + mva: (va if r["file"] in vf else tr).append(r)
        S["title_masked_rows"] = len(mtr) + len(mva)
    S["train"], S["val"] = len(tr), len(va); S["by_trust"] = dict(collections.Counter(r["source"] for r in tr))
    X = XL.load(rcr); XL.assert_clean([r["id"] for r in tr + va], X, "round-8 verified classifier set")
    return tr, va, S

def main(argv=None):
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    f = sp.add_parser("form"); f.add_argument("--pipeline", nargs="+", required=True); f.add_argument("--review", nargs="*", default=[]); f.add_argument("--segments"); f.add_argument("--ink")
    f.add_argument("--blank-runs", nargs="*", default=[]); f.add_argument("--allow-teacher", action="store_true"); f.add_argument("--exclude", nargs="*", default=[]); f.add_argument("--out", required=True)
    r = sp.add_parser("read"); r.add_argument("--reads", nargs="+", required=True); r.add_argument("--kx-registrations", required=True); r.add_argument("--kx-admissions", required=True)
    r.add_argument("--ddi"); r.add_argument("--labs"); r.add_argument("--review-corrections", nargs="*", default=[]); r.add_argument("--exclude", nargs="*", default=[]); r.add_argument("--out", required=True)
    m = sp.add_parser("mask"); m.add_argument("--verified", required=True); m.add_argument("--img-dir", required=True); m.add_argument("--out-dir", required=True); m.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "form":
        rows, S = verify_form(a.pipeline, a.review, a.segments, a.ink, a.blank_runs, a.allow_teacher, exclude_files=a.exclude); X = XL.load(extra=tuple(a.exclude))
        XL.write_jsonl(a.out, rows.values(), X, "verified form labels")
    elif a.cmd == "read":
        rows, S = verify_reads(a.reads, KX.from_files(a.kx_registrations, a.kx_admissions), load_vocab(a.ddi), load_vocab(a.labs), a.review_corrections, exclude_files=a.exclude)
        XL.write_jsonl(a.out, rows.values(), XL.load(extra=tuple(a.exclude)), "verified read labels")
    else:
        rows = masked_rows(list(C.J(a.verified)), a.img_dir, a.out_dir); S = dict(masked=len(rows)); XL.write_jsonl(a.out, rows, XL.load(), "title-masked rows")
    json.dump(S, open(a.out + ".summary.json", "w"), indent=1); print(json.dumps(S))
if __name__ == "__main__": main()
