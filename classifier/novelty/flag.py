"""Flag pages the classifier cannot place confidently. Reasons: no_title_match | low_agreement | catch_all.
Input per page: id, optional printed title, panel votes {model: code}, final code. Pure functions, no network."""
import csv, difflib, json, os, re, collections

HERE = os.path.dirname(os.path.abspath(__file__))
CAT_CSV = os.path.join(HERE, "..", "..", "taxonomy", "form_catalogue.csv")
PANEL_CFG = os.path.join(HERE, "..", "panel_config.json")
TITLE_RATIO = 0.85          # fuzzy title match threshold: below this = no catalogue match
AGREE_MIN = 0.60            # full-panel agreement below this = flagged
# Catch-alls: literal OTHER, the NOT_A_FORM_TITLE bucket, any votable *_OTHER code (e.g. PATIENT_EDUCATION_OTHER) and every code in family OTHER EXCEPT the deliberate
# blank/separator classes (those are intentional, not unfamiliar forms).
CATCH_ALL_EXTRA = {"OTHER", "NOT_A_FORM_TITLE"}
NOT_CATCH_ALL = {"BLANK_OR_STRUCK_THROUGH", "SEPARATOR_OR_NON_RECORD"}
_CONFUSE = str.maketrans({"0": "O", "1": "I", "5": "S", "8": "B", "|": "I", "!": "I"})


def norm_title(t):
    """Case, punctuation, whitespace and common OCR digit/letter confusions folded away."""
    t = (t or "").upper().translate(_CONFUSE)
    t = re.sub(r"[^A-Z\u0080-￿ ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def load_catalogue(path=CAT_CSV):
    rows = list(csv.DictReader(open(path)))
    titles = {}
    for r in rows:
        if r["form_code"] == "NOT_A_FORM_TITLE": continue
        for v in [r["form_name"]] + r["title_variants"].split(" | "):
            n = norm_title(v)
            if n: titles[n] = r["form_code"]
    catch = set(CATCH_ALL_EXTRA) | {r["form_code"] for r in rows if r["family"] == "OTHER" or re.search(r"(^|_)OTHER($|_)", r["form_code"])}
    return titles, catch - NOT_CATCH_ALL, rows


NOISE = {"EVEN", "HOSPITAL", "HOSPITALS", "PAGE", "OF", "FOR", "AND", "THE", "MC", "FORM", "NO"}
MIN_RATIO_LEN = 16     # whole-string fuzzy ratio is only trusted on long titles; short ones need token-level agreement
COVER_MIN = 0.7        # known title's tokens must cover this share of the page title's content tokens


def _tokens(t):
    """Content tokens: header words, page suffixes, form numbers (tokens with digits) and non-Latin translations dropped."""
    raw = [w for w in re.split(r"[^\w]+", (t or "").upper()) if w]
    latin = [w for w in raw if re.fullmatch(r"[A-Z0-9]+", w)]
    pool = latin or raw
    pool = [w for w in pool if not (re.search(r"\d", w) and not re.search(r"[A-Z]{3}", w))] or pool   # form numbers, page numbers
    toks = [norm_title(w) for w in pool]
    return [w for w in toks if w and w not in NOISE]


def _tok_eq(a, b):
    if a == b: return True
    if min(len(a), len(b)) <= 3: return False
    if len(a) >= 4 and b.startswith(a): return True          # abbreviation "DISCH" for DISCHARGE
    return difflib.SequenceMatcher(None, a, b).ratio() >= TITLE_RATIO


def _token_match(tt, kt):
    """Every token of the known title is found in the page title, and those cover >= COVER_MIN of its tokens."""
    if not kt or not tt: return 0.0
    if not all(any(_tok_eq(t, k) for t in tt) for k in kt): return 0.0
    cov = sum(any(_tok_eq(t, k) for k in kt) for t in tt) / len(tt)
    return cov if cov >= COVER_MIN else 0.0


def title_match(title, titles, thr=TITLE_RATIO):
    """-> (score, code|None). Known when: exact; or token-level containment with enough coverage; or, on long titles
    only (>= MIN_RATIO_LEN chars both sides), whole-string fuzzy ratio >= thr. Short titles never match on ratio alone."""
    n = norm_title(title)
    if not n: return 0.0, None
    if n in titles: return 1.0, titles[n]
    tt = _tokens(title); best, code = 0.0, None
    for k, c in titles.items():
        sc = _token_match(tt, _tokens(k))
        if sc == 0.0 and min(len(n), len(k)) >= MIN_RATIO_LEN:
            r = difflib.SequenceMatcher(None, n, k).ratio(); sc = r if r >= thr else 0.0
        if sc > best: best, code = sc, c
    return (best, code) if code else (0.0, None)


def panel_models(cfg=None):
    """Full panel as panel_decide asks it: cheap + full_extra models. Denominator for agreement (panel_decide.classify_page)."""
    c = (cfg or json.load(open(PANEL_CFG)))["classify"]
    return c["cheap_models"] + c["full_extra_models"], c.get("merge", {})


def agreement(votes, cfg=None):
    """Mirrors panel_decide's full-panel rule: n_top / ALL models asked; invalid, junk or missing votes count as
    non-agreeing; merge map applied as in parse_form_code. -> (share, top_code, n_valid)."""
    models, merge = panel_models(cfg)
    v = [merge.get(c, c) for m, c in votes.items() if m in models and c and not str(c).startswith("INVALID")]
    if not v: return 0.0, None, 0
    code, n = collections.Counter(v).most_common(1)[0]
    return n / len(models), code, len(v)


def flag_page(pid, title, votes, final_code, titles, catch, thr=TITLE_RATIO, agree_min=AGREE_MIN):
    """-> {id, reasons:[...], agreement, title_ratio}; empty reasons = familiar."""
    reasons = []
    if title and title.strip():
        ratio, code = title_match(title, titles, thr)
        if code is None: reasons.append("no_title_match")
    else: ratio = None
    share, top, n = agreement(votes)
    if n and share < agree_min: reasons.append("low_agreement")
    if final_code in catch: reasons.append("catch_all")
    return {"id": pid, "reasons": reasons, "agreement": round(share, 3), "title_ratio": None if ratio is None else round(ratio, 3)}


def load_dev(dev_dir):
    """-> list of (id, title, votes, final_code) for ids.txt. Titles come from optional titles.jsonl {id,title}."""
    ids = open(os.path.join(dev_dir, "ids.txt")).read().split()
    want = set(ids)
    votes = collections.defaultdict(dict)
    for f in sorted(os.listdir(dev_dir)):
        if f.startswith("cls_") and f.endswith(".jsonl"):
            m = f[4:-6]
            for l in open(os.path.join(dev_dir, f)):
                j = json.loads(l)
                if j["id"] in want and j.get("form_code"): votes[j["id"]][m] = j["form_code"]
    final = {}
    for l in open(os.path.join(dev_dir, "final_untitled.jsonl")):
        j = json.loads(l)
        if j["id"] in want: final[j["id"]] = j["form_code"]
    tp = os.path.join(dev_dir, "titles.jsonl")
    titles = {}
    if os.path.exists(tp):
        for l in open(tp):
            j = json.loads(l); titles[j["id"]] = j.get("title") or ""
    return [(i, titles.get(i, ""), votes.get(i, {}), final.get(i)) for i in ids]


def run(dev_dir, out_dir):
    titles, catch, _ = load_catalogue()
    out = []
    for pid, title, votes, final in load_dev(dev_dir):
        r = flag_page(pid, title, votes, final, titles, catch)
        r.update(title=title, votes=votes, final=final); out.append(r)
    return out
