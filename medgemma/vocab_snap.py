"""R11 vocabulary snap: post-correct drug and lab-test words in a transcription against Even's lexicons. Pure text, no model.
Drug lexicon = DDI table pack (~/ddi702-packs/ddi-table-*.ddipack, read-only SQLite: molecule names, non-code aliases, brand and formulary first words) -- the same table the DDI API serves.
Lab lexicon = lab parameter names that Opus/Sonnet reads extracted from the lab reports (frequency >= 3). (No CDMSS lab-name export was found on this host: proxy, flagged in the report.)
Rule (conservative, every change logged): a word of >= 5 letters that is NOT a known word (frequency >= 3 in the Opus transcriptions, or in a lexicon) is replaced by the lexicon word at Levenshtein distance 1 (<= 7 letters) or <= 2 (longer),
same first letter, UNIQUE best candidate, and only when the line fits the field: drug words on lines with a medicine cue (tab/cap/inj/syp/mg/ml/route/frequency), lab words on lines with a lab cue (units/count/level/serum...).
  python medgemma/vocab_snap.py build      -> ~/rcr/r11/lex.json        (library: Snapper(...).snap(text) -> (text, changes))"""
import os, re, json, glob, sqlite3, collections, sys
from rapidfuzz.distance import Levenshtein
H = os.path.expanduser("~/rcr"); LEX = f"{H}/r11/lex.json"; PACK = os.path.expanduser("~/ddi702-packs/ddi-table-v1.1.9z2-743085b9.ddipack")
W = re.compile(r"[A-Za-z]{5,}")
DRUG_CUE = re.compile(r"\b(tab|tabs|tablet|cap|caps|capsule|inj|syp|syr|susp|oint|ointment|cream|drops|gel|neb|iv|po|im|sc|stat|bd|tds|od|qid|hs|sos|prn|[0-9.]+\s?(mg|ml|mcg|gm|g|iu|units?)|[0-9]-[0-9]-[0-9])\b", re.I)
LAB_CUE = re.compile(r"(mg ?/ ?dl|mmol|g ?/ ?dl|count|cells|cumm|ratio|level|serum|blood|test|ppbs|fbs|rbs|\bhb\b|u ?/ ?l\b|lakh|report|result|\d+\.\d+)", re.I)
def build():
    c = sqlite3.connect(f"file:{PACK}?mode=ro", uri=True); drug = set()
    pref = set()
    def add(s):
        for w in W.findall(s or ""): drug.add(w.lower())
    for (n,) in c.execute("select preferred_name from molecules"): add(n); pref.update(w.lower() for w in W.findall(n or ""))
    for (a,) in c.execute("select alias_light from aliases where kind != 'gsrs'"): add(a)
    for (b,) in c.execute("select brand_light from brands"):
        m = W.search(b or "");  drug.add(m.group(0).lower()) if m else None
    for (b,) in c.execute("select item_light from formulary_items"):
        m = W.search(b or "");  drug.add(m.group(0).lower()) if m else None
    lab = collections.Counter(); known = collections.Counter()
    for f in glob.glob(f"{H}/teach/out_bedrock*.jsonl"):
        for l in open(f):
            try: d = json.loads(l)
            except Exception: continue
            if "opus" in f:
                for w in W.findall(d.get("transcription") or ""): known[w.lower()] += 1
            fl = d.get("fields")
            for t in (fl.get("tests") or []) if isinstance(fl, dict) else []:
                n = t.get("param_name") if isinstance(t, dict) else None
                if n: lab[n.strip().lower()] += 1
    labw = set()
    for n, k in lab.items():
        if k >= 3:
            for w in W.findall(n): labw.add(w.lower())
    json.dump(dict(pref=sorted(pref), drug=sorted(drug), lab=sorted(labw), known=sorted(w for w, k in known.items() if k >= 3)), open(LEX, "w")); print("drug", len(drug), "lab", len(labw), "known", sum(1 for k in known.values() if k >= 3))
class Snapper:
    def __init__(self, path=LEX):
        L = json.load(open(path)); self.pref = set(L["pref"]); self.known = set(L["known"]) | set(L["drug"]) | set(L["lab"])
        self.by = {"drug": collections.defaultdict(list), "lab": collections.defaultdict(list)}
        for kind in ("drug", "lab"):
            for w in L[kind]: self.by[kind][w[0]].append(w)
    def _cand(self, w, kind):
        k = 1 if len(w) <= 7 else 2; cands = []
        for c in self.by[kind].get(w[0], ()):
            if abs(len(c) - len(w)) > k: continue
            d = Levenshtein.distance(w, c, score_cutoff=k)
            if d <= k: cands.append((d, c))
        if not cands: return None
        bd = min(d for d, _ in cands); top = [c for d, c in cands if d == bd]
        if len(top) > 1 and kind == "drug": top = [c for c in top if c in self.pref]   # tie: only a generic (molecule) name may win, brand/alias junk may not
        return (top[0], bd) if len(top) == 1 else None
    def snap(self, text):
        out, ch = [], []
        for ln, line in enumerate((text or "").split("\n")):
            kinds = [k for k, cue in (("drug", DRUG_CUE), ("lab", LAB_CUE)) if cue.search(line)]
            def rep(m):
                w = m.group(0); lw = w.lower()
                if lw in self.known: return w
                for k in kinds:
                    r = self._cand(lw, k)
                    if r:
                        new = r[0].capitalize() if w[0].isupper() and not w.isupper() else (r[0].upper() if w.isupper() else r[0])
                        ch.append(dict(line=ln, kind=k, src=w, dst=new, dist=r[1])); return new
                return w
            out.append(W.sub(rep, line))
        return "\n".join(out), ch
if __name__ == "__main__":
    if sys.argv[1:] == ["build"]: build()
