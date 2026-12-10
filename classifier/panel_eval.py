"""Replay saved panel outputs through panel_decide's decision logic; no model calls.
  python panel_eval.py cls       <dir> <answer_key.jsonl> [--config panel_config.json]  # decision chain on saved cls votes
  python panel_eval.py blank     <dir> <answer_key.jsonl> [--config ...]                 # blank vote on saved blank votes
  python panel_eval.py agreement <dir> <answer_key.jsonl> [--config ...]                 # 100/80/60% table, as score_cls.py
Reads only cls_<model>.jsonl / <model>.jsonl for registry models (never the key). Options: --key-map, --accept-new-codes.
Answer key: JSONL {"id", "form_code"} (blank mode: blank when form_code is BLANK_OR_STRUCK_THROUGH or SEPARATOR_OR_NON_RECORD).
Prints coverage and accuracy per decided_by. Pages sent to the Opus referee have no saved referee answer, so their
accuracy is reported for the panel plurality (what the referee would be choosing between), marked 'plurality'.
Tune thresholds by editing a copy of panel_config.json and passing --config."""
import argparse, glob, json, os, sys, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import panel_decide as pd

GOLD_BLANK = {"BLANK_OR_STRUCK_THROUGH", "SEPARATOR_OR_NON_RECORD"}


def load_saved(d, models, exclude=()):
    """-> (cls, blank): {model: {id: row}}. Reads only cls_<model>.jsonl (rows {id, form_code}) and <model>.jsonl
    (rows {id, blank, struck}, or {id, form_code}) where <model> is a registry name in `models`; any other file
    (the answer key, notes) and any path in `exclude` is ignored. Error rows are skipped."""
    cls, blank = {}, {}
    skip = {os.path.realpath(x) for x in exclude}
    for f in sorted(glob.glob(os.path.join(d, "*.jsonl"))):
        if os.path.realpath(f) in skip: continue
        name = os.path.basename(f)[:-6]; name = name[4:] if name.startswith("cls_") else name
        if name not in models: continue
        for l in open(f):
            if not l.strip(): continue
            r = json.loads(l)
            if "error" in r or "id" not in r: continue
            if "form_code" in r: cls.setdefault(name, {})[r["id"]] = r
            elif "blank" in r: blank.setdefault(name, {})[r["id"]] = r
    return cls, blank


def parse_key_map(s):
    """'A=B,C=D' -> {A: B, C: D}; empty string -> {}."""
    return dict(x.split("=", 1) for x in s.split(",") if x.strip()) if s else {}


def parse_new_codes(arg, current_codes=()):
    """--accept-new-codes: comma list of codes; or a file: an older catalogue CSV (header has form_code) -> codes the
    current catalogue added since; else one code per line. Pages the panel answers with such a code count as correct
    (the old answer key could not name them)."""
    if not arg: return set()
    if os.path.exists(arg):
        txt = open(arg).read()
        if txt.split("\n", 1)[0].split(",")[0].strip() == "form_code" or "form_code" in txt.split("\n", 1)[0]:
            import csv
            old = {r["form_code"] for r in csv.DictReader(txt.splitlines())}
            return set(current_codes) - old
        return {x.strip() for x in txt.splitlines() if x.strip()}
    return {x.strip() for x in arg.split(",") if x.strip()}


def load_key(path, merge):
    k = {}
    for l in open(path):
        r = json.loads(l); k[r["id"]] = merge.get(r["form_code"], r["form_code"])
    return k


class Replay:
    """caller_for(model) returns a caller bound to the current page id; missing saved answer -> raises (an errored vote)."""
    def __init__(self, saved, field):
        self.saved, self.field, self.page = saved, field, None
        self._tl = None
    def caller_for(self, name, role=None):
        def call(image, system, user):
            r = self.saved.get(name, {}).get(image.decode())
            if r is None: raise LookupError("no saved answer")
            if self.field == "form_code": return json.dumps({"form_code": r["form_code"]})
            return json.dumps({"blank": r["blank"], "struck_through": r.get("struck", False)})
        return call


def replay_cls(saved, key, cfg, catalogue, new_codes=()):
    rp = Replay(saved, "form_code")
    # a form code the saved run flagged INVALID:* is an unknown code
    panel = pd.Panel(cfg, caller_for=rp.caller_for, catalogue=catalogue, sleep=lambda s: None)
    panel._prompt = ""  # unused by the replay caller
    panel._referee = lambda image, cands, votes: cands[0]  # no saved referee answers: score the plurality
    rows = []
    for pid, gold in key.items():
        if not any(pid in saved.get(m, {}) for m in saved): continue
        r = panel.classify_page(pid.encode())
        pred = r["form_code"]  # for referee pages this is the panel plurality
        rows.append((r["decided_by"], pred == gold or pred in new_codes))
    return rows


def replay_blank(saved, key, cfg, catalogue):
    rp = Replay(saved, "blank")
    panel = pd.Panel(cfg, caller_for=rp.caller_for, catalogue=catalogue, pixel_fn=lambda b: ("unsure", 0.0), sleep=lambda s: None)
    rows = []
    for pid, gold in key.items():
        r = panel.is_blank(pid.encode())
        if r["blank"] is None: rows.append((r["decided_by"], False)); continue
        rows.append((r["decided_by"], r["blank"] == (gold in GOLD_BLANK)))
    return rows


def agreement_table(saved, key, cfg, min_pages=190, thresholds=(1.0, 0.8, 0.6), new_codes=()):
    """Same as score_cls.py: plurality over every saved model with >= min_pages answers; share = top / models that answered
    the page (an INVALID answer is an answer). Returns [(threshold, covered, correct, n_pages)]."""
    merge = cfg["classify"].get("merge", {})
    names = [m for m in saved if len(saved[m]) >= min_pages]
    ids = [i for i in key if any(i in saved[m] for m in names)]
    out = []
    for t in thresholds:
        cov = ok = 0
        for i in ids:
            ans = [merge.get(saved[m][i]["form_code"], saved[m][i]["form_code"]) for m in names if i in saved[m]]
            c, n = collections.Counter(ans).most_common(1)[0]
            if n / len(ans) >= t: cov += 1; ok += (c == key[i]) or c in new_codes
        out.append((t, cov, ok, len(ids)))
    return names, out


def report_agreement(names, table):
    print(f"agreement over {len(names)} models: {', '.join(names)}")
    print(f"{'agree >=':10s} {'pages':>6s} {'coverage':>9s} {'correct':>8s}")
    for t, cov, ok, n in table:
        print(f"{t:10.0%} {cov:6d} {cov/max(n,1):9.1%} {ok/max(cov,1):8.1%}")


def report(rows, mode):
    n = len(rows); by = collections.defaultdict(lambda: [0, 0])
    for d, ok in rows: by[d][0] += 1; by[d][1] += ok
    print(f"{mode}: {n} pages")
    print(f"{'decided_by':20s} {'pages':>6s} {'coverage':>9s} {'correct':>8s} {'accuracy':>9s}")
    for d, (c, ok) in sorted(by.items(), key=lambda x: -x[1][0]):
        tag = " (plurality)" if d == "opus_adjudicator" else ""
        print(f"{d:20s} {c:6d} {c/n:9.1%} {ok:8d} {ok/c:9.1%}{tag}")
    print(f"{'ALL':20s} {n:6d} {1:9.1%} {sum(o for _, o in rows):8d} {sum(o for _, o in rows)/max(n,1):9.1%}")


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("mode", choices=["cls", "blank", "agreement"]); ap.add_argument("dir"); ap.add_argument("key")
    ap.add_argument("--config")
    ap.add_argument("--key-map", default="ADVICE_ON_DISCHARGE=DISCHARGE_SUMMARY", help="A=B,C=D: rename codes in the key and in the votes (default merges advice-on-discharge)")
    ap.add_argument("--accept-new-codes", default="", help="comma list, or a file (older catalogue CSV = diff against the current one; or one code per line)")
    ap.add_argument("--min-pages", type=int, default=190, help="agreement mode: only models with at least this many answers vote")
    a = ap.parse_args(argv)
    cfg = pd.load_config(a.config); catalogue = pd.load_catalogue()
    kmap = parse_key_map(a.key_map); cfg["classify"]["merge"] = kmap
    new = parse_new_codes(a.accept_new_codes, catalogue[1])
    key = load_key(a.key, kmap)
    cls, blank = load_saved(a.dir, cfg["models"], exclude=[a.key])
    if a.mode == "cls": report(replay_cls(cls, key, cfg, catalogue, new), "classification")
    elif a.mode == "agreement": report_agreement(*agreement_table(cls, key, cfg, min_pages=a.min_pages, new_codes=new))
    else: report(replay_blank(blank, key, cfg, catalogue), "blank")


if __name__ == "__main__": main()
