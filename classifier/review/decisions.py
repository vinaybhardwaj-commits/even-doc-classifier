"""Human review decisions: append-only JSONL, read by the resolver as overrides, exported as labelled examples.

One decision per line:
  {"decision_id","ts","user","hospital","sha256","action", ...}
  action = link          + individual_id, uhid, admission_ip (optional)   link the file (or part) to that patient
         | not_patient   + individual_id                                  this file is not that patient
         | split         + split_at (page N: a new part starts at N)      each part relinks on its own
         | form          + page, form_code                                set the form type of one page
         | outside       (+ note)                                         outside record / other hospital: never linked
         | note          + note
  part: optional "p<from>-<to>" - the decision is about one part of a split file (key = sha256 or sha256#p<from>-<to>).
Later decisions beat earlier ones (ts order, file order on ties)."""
import datetime as dt, glob, json, os, uuid

ACTIONS = ("link", "not_patient", "split", "form", "outside", "note")


def now(): return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def part_key(sha, first=None, last=None):
    return sha if first is None else f"{sha}#p{first}-{last}"


def make(user, hospital, sha, action, part=None, **kw):
    if action not in ACTIONS: raise ValueError(f"unknown action {action!r}")
    d = {"decision_id": uuid.uuid4().hex, "ts": now(), "user": user, "hospital": hospital, "sha256": sha, "action": action, **kw}
    if part: d["part"] = part
    return d


def check(d):
    """-> error string or None. Used by the app before it writes, and by the loader to skip junk lines."""
    if not isinstance(d, dict) or d.get("action") not in ACTIONS: return "unknown action"
    if not d.get("sha256") or not d.get("user"): return "needs sha256 and user"
    a = d["action"]
    if a == "link" and not d.get("individual_id"): return "link needs individual_id"
    if a == "not_patient" and not d.get("individual_id"): return "not_patient needs individual_id"
    if a == "split" and not (isinstance(d.get("split_at"), int) and d["split_at"] >= 2): return "split needs split_at >= 2"
    if a == "form" and not (isinstance(d.get("page"), int) and d.get("form_code")): return "form needs page and form_code"
    return None


def key_of(d): return f"{d['sha256']}#{d['part']}" if d.get("part") else d["sha256"]


def read_lines(texts):
    out = []
    for n, t in enumerate(texts):
        for i, l in enumerate(t.splitlines()):
            try: d = json.loads(l)
            except ValueError: continue
            if check(d) is None: out.append((d.get("ts") or "", n, i, d))
    out.sort(key=lambda x: x[:3])
    return [x[3] for x in out]


def load_dir(path):
    """Local copy of review/decisions/ (tests, offline replays)."""
    return read_lines(open(p).read() for p in sorted(glob.glob(os.path.join(path, "*.jsonl"))))


class Overrides:
    """What the decisions say about each file key. Built once per run: Overrides(decisions)."""
    def __init__(self, decisions=(), hospital=None):
        """hospital: when given, only decisions made for that hospital count (a decision's sha256 alone is not enough)."""
        self.by, self.hospital = {}, hospital
        for d in decisions:
            if hospital and d.get("hospital") != hospital: continue
            self._add(d)

    def _slot(self, key):
        return self.by.setdefault(key, {"link": None, "outside": None, "rejected": {}, "splits": set(), "forms": {}, "notes": [], "ids": []})

    def _add(self, d):
        s = self._slot(key_of(d)); a = d["action"]; s["ids"].append(d["decision_id"])
        if a == "link":
            s["link"], s["outside"] = d, None
            s["rejected"].pop(d["individual_id"], None)             # a later link to a patient overrides an earlier "not this patient"
        elif a == "outside": s["outside"], s["link"] = d, None
        elif a == "not_patient":
            s["rejected"][d["individual_id"]] = d
            if s["link"] and s["link"]["individual_id"] == d["individual_id"]: s["link"] = None
        elif a == "split": s["splits"].add(d["split_at"])
        elif a == "form": s["forms"][d["page"]] = d
        elif a == "note": s["notes"].append(d)

    def get(self, key): return self.by.get(key)
    def link(self, key): return (self.by.get(key) or {}).get("link")
    def outside(self, key): return (self.by.get(key) or {}).get("outside")
    def rejected(self, key):
        """Patients a human said this file is not. A whole-file rejection also holds for every part of a split file."""
        own = set((self.by.get(key) or {}).get("rejected", {}))
        if "#" in key: own |= set((self.by.get(key.split("#")[0]) or {}).get("rejected", {}))
        return own
    def splits(self, sha): return sorted((self.by.get(sha) or {}).get("splits", ()))
    def forms(self, sha): return {p: d["form_code"] for p, d in (self.by.get(sha) or {}).get("forms", {}).items()}

    def resolved(self, key):
        """True when a person has settled where the file goes: linked, outside, or (for a split file) split. A rejection alone is not resolved."""
        s = self.by.get(key) or {}
        return bool(s.get("link") or s.get("outside") or s.get("splits"))

    def __bool__(self): return bool(self.by)


def page_count(pages, n_pages, cuts):
    """THE page count for splitting: pages = page numbers any source lists for the file (page-form table, identity reads), n_pages = the
    pages-table count if known. Ladder, review records and Path B all call this, so they cut a file into the same parts."""
    return max([*pages, n_pages or 0, *cuts, 0])


def part_ranges(pages, n_pages, cuts):
    """-> [(first, last)] for a file with split cut points; [] when the file is not split."""
    cs = sorted({c for c in cuts})
    return split_parts(page_count(pages, n_pages, cs), cs) if cs else []


def split_parts(pages_n, cuts):
    """pages 1..n and cut points [N...] (a part starts at each N) -> [(first, last)]. Cuts outside 2..n are ignored."""
    cs = sorted({c for c in cuts if 2 <= c <= pages_n})
    starts = [1] + cs
    return [(s, (starts[i + 1] - 1 if i + 1 < len(starts) else pages_n)) for i, s in enumerate(starts)]


def training_examples(decisions, records):
    """Labelled examples for MedGemma training from human decisions. records: {sha256: review record}.
    Each example is one line: {task, sha256, ... label}. No page text; page images are referenced by key."""
    out = []
    for d in decisions:
        rec = records.get(d["sha256"]) or {}
        base = {"decision_id": d["decision_id"], "sha256": d["sha256"], "hospital": d.get("hospital"), "by": d["user"], "ts": d["ts"], "label_source": "human_review"}
        a = d["action"]
        if a in ("link", "not_patient"):
            cands = {c["individual_id"]: c for c in rec.get("candidates", [])}
            c = cands.get(d["individual_id"], {})
            out.append({**base, "task": "patient_link", "label": "same" if a == "link" else "different", "individual_id": d["individual_id"],
                        "uhid": d.get("uhid") or c.get("uhid"), "admission_ip": d.get("admission_ip"), "part": d.get("part"),
                        "evidence_for": c.get("for", []), "evidence_against": c.get("against", []), "reasons": rec.get("reasons", []),
                        "identity_reads": rec.get("identity_reads", []), "page_images": [p.get("image") for p in rec.get("pages", [])]})
        elif a == "form":
            pg = next((p for p in rec.get("pages", []) if p["page"] == d["page"]), {})
            out.append({**base, "task": "page_form", "page": d["page"], "label": d["form_code"], "model_form": pg.get("form_code"), "image": pg.get("image")})
        elif a == "outside":
            out.append({**base, "task": "outside_record", "label": "outside", "reasons": rec.get("reasons", []), "page_images": [p.get("image") for p in rec.get("pages", [])]})
        elif a == "split":
            out.append({**base, "task": "split_point", "label": d["split_at"], "page_images": [p.get("image") for p in rec.get("pages", [])]})
    return out
