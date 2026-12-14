"""/review: the review queue for files the pipeline did not file automatically.
Reads review records and indexes from the mirror bucket (written by classifier.review), shows page images through signed URLs,
and appends decisions as new objects under review/decisions/ (never rewritten; the resolver reads them as overrides).
Reviewers and admins only. Logs carry ids and counts, never names."""
import csv, datetime as dt, io, json, os, re, time, uuid, logging
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response
from mrdcommon.store import PreconditionFailed

log = logging.getLogger("mrd.review")
HERE = os.path.dirname(os.path.abspath(__file__))
ROLES = ("reviewer", "admin")
ACTIONS = ("link", "not_patient", "split", "form", "outside", "note")
HOSPITALS = ("EHRC", "EHBR")
KEY_RE = re.compile(r"^[0-9a-f]{64}(#p\d+-\d+)?$")
FORM_RE = re.compile(r"^[A-Z0-9_]{2,80}$")
PAGE = 50


def _now(): return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Cache:
    def __init__(self, ttl, clock=time.time): self.ttl, self.clock, self.v, self.at = ttl, clock, None, -1e18
    def get(self, fn):
        if self.v is None or self.clock() - self.at > self.ttl: self.v, self.at = fn(), self.clock()
        return self.v
    def clear(self): self.v = None


class Review:
    def __init__(self, mirror, ttl=20):
        self.m = mirror
        self._idx = {h: Cache(ttl) for h in HOSPITALS}
        self._dec_files, self._dec = {}, []

    # ---- reading ----
    def index(self, hospital):
        def load():
            rows = []
            for k in self.m.list(f"review/{hospital}/index/"):
                if k.endswith(".csv"): rows += list(csv.DictReader(io.StringIO(self.m.get_bytes(k).decode())))
            return rows
        return self._idx[hospital].get(load)

    def decisions(self):
        """All decisions, oldest first. Only objects not seen before are fetched."""
        for k in self.m.list("review/decisions/"):
            if k in self._dec_files or not k.endswith(".jsonl"): continue
            try: lines = [json.loads(l) for l in self.m.get_bytes(k).decode().splitlines() if l.strip()]
            except ValueError: lines = []
            self._dec_files[k] = lines
            self._dec = sorted([d for v in self._dec_files.values() for d in v], key=lambda d: d.get("ts", ""))
        return self._dec

    def state(self, key):
        """What the decisions so far say about one file key: settled?, link, rejected, splits, forms, notes."""
        s = {"settled": None, "link": None, "outside": False, "rejected": [], "splits": [], "forms": {}, "notes": []}
        rej = {}
        for d in self.decisions():
            k = d["sha256"] + (f"#{d['part']}" if d.get("part") else "")
            if k != key: continue
            a = d["action"]
            if a == "link": s["link"], s["outside"] = d, False; rej.pop(d["individual_id"], None)
            elif a == "outside": s["outside"], s["link"] = True, None
            elif a == "not_patient":
                rej[d["individual_id"]] = d
                if s["link"] and s["link"]["individual_id"] == d["individual_id"]: s["link"] = None
            elif a == "split": s["splits"] = sorted({*s["splits"], d["split_at"]})
            elif a == "form": s["forms"][d["page"]] = d["form_code"]
            elif a == "note": s["notes"].append({"user": d["user"], "ts": d["ts"], "note": d.get("note", "")})
        s["rejected"] = sorted(rej)
        s["settled"] = "link" if s["link"] else "outside" if s["outside"] else "split" if s["splits"] else None
        return s

    def settled_keys(self):
        out = {}
        for d in self.decisions():
            k = d["sha256"] + (f"#{d['part']}" if d.get("part") else "")
            if d["action"] in ("link", "outside", "split"): out[k] = d["action"]
        # a later not_patient on the linked patient unsettles; recompute exactly for the few keys affected
        for k in [k for k, a in out.items() if a == "link"]:
            if not self.state(k)["link"]: out.pop(k)
        return out

    def record(self, hospital, key):
        return self.m.get_json(f"review/{hospital}/{key}.json")

    # ---- decide ----
    def check(self, rec, body):
        a = body.get("action")
        if a not in ACTIONS: return "Unknown action."
        d = {"action": a}
        cands = {c["individual_id"]: c for c in rec.get("candidates", [])}
        if a in ("link", "not_patient"):
            c = cands.get(body.get("individual_id"))
            if not c: return "Choose one of the candidate patients shown."
            d["individual_id"], d["uhid"] = c["individual_id"], c["uhid"]
            if a == "link" and body.get("admission_ip"):
                if body["admission_ip"] not in {x["ip"] for x in c.get("admissions", [])}: return "Choose one of that patient's admissions shown."
                d["admission_ip"] = body["admission_ip"]
        elif a == "split":
            n = body.get("split_at")
            if not (isinstance(n, int) and 2 <= n <= rec.get("n_pages", 0)): return "The new part must start on page 2 or later, inside the file."
            if rec.get("part"): return "This part has already been split off; split the whole file instead."
            d["split_at"] = n
        elif a == "form":
            if not (isinstance(body.get("page"), int) and body["page"] in {p["page"] for p in rec.get("pages", [])}): return "Choose a page of this file."
            if not FORM_RE.match(str(body.get("form_code", ""))): return "Form type must be a form code such as DISCHARGE_SUMMARY."
            d["page"], d["form_code"] = body["page"], body["form_code"]
        if body.get("note"):
            d["note"] = str(body["note"])[:2000]
        elif a == "note": return "Write a note first."
        return d

    def write(self, user, rec, d):
        d = {"decision_id": uuid.uuid4().hex, "ts": _now(), "user": user, "hospital": rec["hospital"], "sha256": rec["sha256"], **d}
        if rec.get("part"): d["part"] = rec["part"]
        key = f"review/decisions/{d['ts'].replace(':', '').replace('.', '')}-{d['decision_id'][:12]}.jsonl"
        try: self.m.put_bytes(key, (json.dumps(d, ensure_ascii=False) + "\n").encode(), "application/x-ndjson", if_generation=0)
        except PreconditionFailed: raise HTTPException(409, "Please try again.")
        self._dec_files[key] = [d]
        self._dec = sorted([x for v in self._dec_files.values() for x in v], key=lambda x: x.get("ts", ""))
        return d


def register(app, me, mirror, ttl=20):
    R = Review(mirror, ttl)
    app.state.review = R

    def need(request):
        u = me(request)
        if u["role"] not in ROLES: raise HTTPException(403, "Only reviewers can use the review screen.")
        return u

    def hosp(h):
        if h not in HOSPITALS: raise HTTPException(400, "Unknown hospital.")
        return h

    @app.get("/review")
    def page(): return FileResponse(os.path.join(HERE, "static", "review.html"))

    @app.get("/api/review/queue")
    def queue(request: Request, hospital: str = "EHRC", reason: str = "", batch: str = "", q: str = "", done: int = 0, offset: int = 0):
        need(request); hosp(hospital)
        rows, settled = R.index(hospital), R.settled_keys()
        reasons = {}
        out = []
        for r in rows:
            if (r["key"] in settled) and not done: continue
            if r["key"] not in settled or done: reasons[r["primary_reason"]] = reasons.get(r["primary_reason"], 0) + 1
            if reason and reason not in r["reasons"].split(";"): continue
            if batch and r["batch_id"] != batch: continue
            if q and q.lower() not in (r["file"] + " " + r["source_folder"]).lower(): continue
            out.append({**{k: r[k] for k in ("key", "sha256", "batch_id", "primary_reason", "n_pages", "source_folder", "file", "top_uhid", "top_score", "unsure_pages")},
                        "reasons": r["reasons"].split(";"), "settled": settled.get(r["key"])})
        return {"hospital": hospital, "total": len(out), "offset": offset, "items": out[offset: offset + PAGE], "reason_counts": reasons,
                "batches": sorted({r["batch_id"] for r in rows}), "open": sum(1 for r in rows if r["key"] not in settled), "hospitals": list(HOSPITALS)}

    @app.get("/api/review/file")
    def file_view(request: Request, hospital: str, key: str):
        need(request); hosp(hospital)
        if not KEY_RE.match(key): raise HTTPException(400, "Bad file id.")
        rec = R.record(hospital, key)
        if not rec: raise HTTPException(404, "No such review file.")
        pages = []
        for p in rec["pages"]:
            url = None
            try: url = mirror.signed_url(p["image"], 15)
            except Exception: url = None                   # no signing rights: the page falls back to the proxy route below
            pages.append({**p, "url": url, "proxy": f"/api/review/image?hospital={hospital}&key={key}&page={p['page']}"})
        return {"record": {**rec, "pages": pages}, "state": R.state(key)}

    @app.get("/api/review/image")
    def image(request: Request, hospital: str, key: str, page: int):
        need(request); hosp(hospital)
        if not KEY_RE.match(key): raise HTTPException(400, "Bad file id.")
        k = f"review/pages/{key.split('#')[0]}/{int(page)}.jpg"
        if not mirror.exists(k): raise HTTPException(404, "No such page image.")
        return Response(mirror.get_bytes(k), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})

    @app.post("/api/review/decide")
    async def decide(request: Request):
        u = need(request)
        body = await request.json()
        hospital, key = hosp(body.get("hospital")), str(body.get("key", ""))
        if not KEY_RE.match(key): raise HTTPException(400, "Bad file id.")
        rec = R.record(hospital, key)
        if not rec: raise HTTPException(404, "No such review file.")
        d = R.check(rec, body)
        if isinstance(d, str): raise HTTPException(400, d)
        w = R.write(u["email"], rec, d)
        R._idx[hospital].clear()
        log.info("review decision hospital=%s key=%s action=%s", hospital, key[:12], d["action"])
        return {"decision_id": w["decision_id"], "state": R.state(key)}
    return R
