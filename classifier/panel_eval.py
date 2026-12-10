"""Replay saved panel outputs through panel_decide's decision logic; no model calls.
  python panel_eval.py cls   <dir> <answer_key.jsonl> [--config panel_config.json]   # reads <dir>/cls_<model>.jsonl
  python panel_eval.py blank <dir> <answer_key.jsonl> [--config ...]                  # reads <dir>/<model>.jsonl
Answer key: JSONL {"id", "form_code"} (blank mode: blank when form_code is BLANK_OR_STRUCK_THROUGH or SEPARATOR_OR_NON_RECORD).
Prints coverage and accuracy per decided_by. Pages sent to the Opus referee have no saved referee answer, so their
accuracy is reported for the panel plurality (what the referee would be choosing between), marked 'plurality'.
Tune thresholds by editing a copy of panel_config.json and passing --config."""
import argparse, glob, json, os, sys, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import panel_decide as pd

GOLD_BLANK = {"BLANK_OR_STRUCK_THROUGH", "SEPARATOR_OR_NON_RECORD"}


def load_saved(d, prefix):
    out = {}
    for f in sorted(glob.glob(os.path.join(d, prefix + "*.jsonl"))):
        name = os.path.basename(f)[len(prefix):-6]
        if prefix == "" and name.startswith("cls_"): continue
        out[name] = {}
        for l in open(f):
            r = json.loads(l)
            if "error" not in r: out[name][r["id"]] = r
    return out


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
    def caller_for(self, name):
        def call(image, system, user):
            r = self.saved.get(name, {}).get(image.decode())
            if r is None: raise LookupError("no saved answer")
            if self.field == "form_code": return json.dumps({"form_code": r["form_code"]})
            return json.dumps({"blank": r["blank"], "struck_through": r.get("struck", False)})
        return call


def replay_cls(saved, key, cfg, catalogue):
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
        rows.append((r["decided_by"], pred == gold))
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
    ap = argparse.ArgumentParser(); ap.add_argument("mode", choices=["cls", "blank"]); ap.add_argument("dir"); ap.add_argument("key")
    ap.add_argument("--config"); a = ap.parse_args(argv)
    cfg = pd.load_config(a.config); catalogue = pd.load_catalogue()
    key = load_key(a.key, cfg["classify"].get("merge", {}))
    if a.mode == "cls": report(replay_cls(load_saved(a.dir, "cls_"), key, cfg, catalogue), "classification")
    else: report(replay_blank(load_saved(a.dir, ""), key, cfg, catalogue), "blank")


if __name__ == "__main__": main()
