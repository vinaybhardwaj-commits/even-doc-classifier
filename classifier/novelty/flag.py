"""Flag pages the classifier cannot place confidently. Reasons: no_title_match | low_agreement | catch_all.
Input per page: id, optional printed title, panel votes {model: code}, final code. Pure functions, no network."""
import csv, difflib, json, os, re, collections

HERE = os.path.dirname(os.path.abspath(__file__))
CAT_CSV = os.path.join(HERE, "..", "..", "taxonomy", "form_catalogue.csv")
TITLE_RATIO = 0.85          # fuzzy title match threshold: below this = no catalogue match
AGREE_MIN = 0.60            # full-panel agreement below this = flagged
# Catch-alls: literal OTHER, the NOT_A_FORM_TITLE bucket and every code in family OTHER EXCEPT the deliberate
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
    catch = set(CATCH_ALL_EXTRA) | {r["form_code"] for r in rows if r["family"] == "OTHER"}
    return titles, catch - NOT_CATCH_ALL, rows


def title_match(title, titles, thr=TITLE_RATIO):
    """-> (best_ratio, code|None). A title is known when its best ratio >= thr."""
    n = norm_title(title)
    if not n: return 0.0, None
    if n in titles: return 1.0, titles[n]
    best, code = 0.0, None
    for k, c in titles.items():
        r = difflib.SequenceMatcher(None, n, k).ratio()
        if r > best: best, code = r, c
    return (best, code) if best >= thr else (best, None)


def agreement(votes):
    """Top-code share of the valid votes cast. -> (share, top_code, n_votes). Invalid/error votes are ignored."""
    v = [c for c in votes.values() if c and not str(c).startswith("INVALID")]
    if not v: return 0.0, None, 0
    code, n = collections.Counter(v).most_common(1)[0]
    return n / len(v), code, len(v)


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
