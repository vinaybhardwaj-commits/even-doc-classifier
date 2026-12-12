"""Decide linked / unlinked for one file's page identity. Fail closed: any doubt -> unlinked with a reason.
Sources are pluggable: RowsSource (DB13 rows exported as CSV/JSONL) or FirestoreSource (read-only, live service)."""
import csv, json
from dataclasses import dataclass, field, asdict
from datetime import timedelta
from . import normalize as N
from . import family as F

REASONS = ("no_uhid", "uhid_not_found", "uhid_ambiguous", "name_mismatch", "admission_not_found",
           "admission_date_mismatch", "outside_record", "relationship_name", "mixed_identity")
AGE_YOUNGER_TOLERANCE = 2.0   # page age below registry age
AGE_OLDER_TOLERANCE = 5.0     # registry age is a snapshot; the page may be older


@dataclass
class Decision:
    status: str                      # linked | unlinked
    reason: str = ""                 # one of REASONS when unlinked
    uhid: str = ""                   # normalised UHID read from the page
    individual_id: str = ""
    encounter_id: str = ""           # canonical IP number of the matched admission
    admission: str = "unknown"       # matched | inferred | unknown
    detail: str = ""
    def to_dict(self): return asdict(self)


def _unlinked(reason, uhid="", detail=""):
    return Decision("unlinked", reason, uhid=uhid or "", detail=detail)


# ---------------- sources ----------------
def _read_rows(path):
    if path is None: return []
    if str(path).endswith((".jsonl", ".json")):
        return [json.loads(l) for l in open(path) if l.strip()]
    return list(csv.DictReader(open(path, newline="")))


def _as_list(v):
    if v is None or v == "": return []
    if isinstance(v, (list, tuple)): return [str(x) for x in v]
    s = str(v).strip()
    if s.startswith("["):
        try: return [str(x) for x in json.loads(s)]
        except ValueError: pass
    return [x.strip().strip('"') for x in s.strip("{}").split(",") if x.strip()]


class RowsSource:
    """individuals: individual_id, kx_uhid, old_kx_uhids, name (or full_name)
    registrations: uhid, patient_name, gender, age, hospital_uid
    admissions: encounter_id, uhid, hospital_uid, admission_date_time, discharge_date (optional)"""
    def __init__(self, individuals=(), registrations=(), admissions=()):
        self.by_uhid, self.regs, self.adms = {}, {}, {}
        for r in individuals:
            iid = str(r.get("individual_id") or r.get("id") or "").strip()
            if not iid: raise ValueError("individuals rows need an explicit individual_id (or id) column; refusing to run")
            ind = {"individual_id": iid, "kx_uhid": (r.get("kx_uhid") or "").strip().upper(),
                   "old": [x.strip().upper() for x in _as_list(r.get("old_kx_uhids"))], "name": r.get("name") or r.get("full_name") or ""}
            for u in {ind["kx_uhid"], *ind["old"]} - {""}:
                self.by_uhid.setdefault(u, []).append(ind)
        for r in registrations: self.regs.setdefault(str(r.get("uhid", "")).strip().upper(), []).append(r)
        for r in admissions: self.adms.setdefault(str(r.get("uhid", "")).strip().upper(), []).append(r)

    @classmethod
    def from_files(cls, individuals, registrations=None, admissions=None):
        return cls(_read_rows(individuals), _read_rows(registrations), _read_rows(admissions))

    def individuals(self, uhid): return self.by_uhid.get(uhid, [])
    def registrations(self, uhids): return [r for u in uhids for r in self.regs.get(u, [])]
    def admissions(self, uhids): return [r for u in uhids for r in self.adms.get(u, [])]


class FirestoreSource:
    """Read-only Firestore lookup for the live service. Collection/field names are configurable and UNVERIFIED
    against even-prod; confirm before use. Never writes."""
    def __init__(self, client, individuals="individuals", registrations="kx_patient_registrations", admissions="kx_ip_admissions"):
        self.c, self.col = client, (individuals, registrations, admissions)
    def individuals(self, uhid):
        out = {}
        coll = self.c.collection(self.col[0])
        for d in list(coll.where("kx_uhid", "==", uhid).stream()) + list(coll.where("old_kx_uhids", "array_contains", uhid).stream()):
            r = d.to_dict() or {}
            out[d.id] = {"individual_id": d.id, "kx_uhid": (r.get("kx_uhid") or "").upper(),
                         "old": [x.upper() for x in r.get("old_kx_uhids") or []], "name": r.get("name") or r.get("full_name") or ""}
        return list(out.values())
    def registrations(self, uhids):
        return [d.to_dict() for u in uhids for d in self.c.collection(self.col[1]).where("uhid", "==", u).stream()]
    def admissions(self, uhids):
        return [d.to_dict() for u in uhids for d in self.c.collection(self.col[2]).where("uhid", "==", u).stream()]


# ---------------- decision ----------------
def _admission(src, uhids, ident, hospital_uid):
    """-> (Decision-fields dict) or (reason, detail). Admission linkage rules:
    IP number present -> must match an admission (same hospital when known); if a document date is present it must
    fall in [admission-1d, discharge+1d] (no upper bound when discharge unknown).
    No IP number -> date (if any) picks the single admission whose window contains it, else admission stays unknown."""
    adms = []
    for a in src.admissions(uhids):
        h = a.get("hospital_uid") or ""
        if hospital_uid and h and h != hospital_uid: continue
        adms.append((a, N.normalize_ip(a.get("encounter_id"), h or hospital_uid), N.parse_date(a.get("admission_date_time")),
                     N.parse_date(a.get("discharge_date"))))
    ddate = N.parse_date(ident.get("document_date"))
    def in_window(adm_d, dis_d):
        if not (ddate and adm_d): return None
        return ddate >= adm_d - timedelta(days=1) and (dis_d is None or ddate <= dis_d + timedelta(days=1))
    ip = N.normalize_ip(ident.get("ip_number"), hospital_uid)
    if ip:
        hits = [x for x in adms if x[1] == ip]
        if not hits and uhids and all(u.startswith("AH") for u in uhids):
            return {"encounter_id": "", "admission": "pre_kx"}      # Altius era: its IP numbers are not in KX (KX starts 2025); patient link stands
        if not hits: return "admission_not_found", f"no admission {ip}"
        if len({(x[1], x[0].get("hospital_uid")) for x in hits}) > 1: return "admission_not_found", "ip matches several hospitals"
        a, _, adm_d, dis_d = hits[0]
        if ddate and not adm_d: return "admission_date_mismatch", "admission has no date to check document date against"
        if ddate and adm_d and not in_window(adm_d, dis_d):
            return "admission_date_mismatch", f"doc date {ddate} outside admission {adm_d}..{dis_d}"
        return {"encounter_id": ip, "admission": "matched"}
    if ddate:
        hits = [x for x in adms if in_window(x[2], x[3])]
        if len(hits) == 1 and hits[0][3] is not None:   # inferred only from a closed, unique window
            return {"encounter_id": hits[0][1] or "", "admission": "inferred"}
    return {"encounter_id": "", "admission": "unknown"}


def decide(ident, src, pages=None, fuzzy_names=False):
    """ident: dict with uhid, ip_number, patient_name, age_sex, hospital, document_date (raw page strings)."""
    hospital_uid, hlabel = N.normalize_hospital(ident.get("hospital"))
    uhid = N.normalize_uhid(ident.get("uhid"))
    if hlabel and not hospital_uid:
        return _unlinked("outside_record", uhid, f"hospital={hlabel[:40]}")
    if not str(ident.get("uhid") or "").strip(): return _unlinked("no_uhid")
    if not uhid: return _unlinked("no_uhid", detail="unparseable")
    pages = ident.get("pages") if pages is None else pages
    bad = F.flag_pages(pages) if pages else []
    if bad: return _unlinked("mixed_identity", uhid, f"pages {[i + 1 for i in bad][:10]} differ from page 1")
    inds = {i["individual_id"]: i for i in src.individuals(uhid) if i["individual_id"]}
    if len(inds) < len(src.individuals(uhid)): return _unlinked("uhid_ambiguous", uhid, "individual without id")
    if not inds: return _unlinked("uhid_not_found", uhid)
    if len(inds) > 1: return _unlinked("uhid_ambiguous", uhid, f"{len(inds)} individuals")
    ind = next(iter(inds.values()))
    uhids = sorted({ind["kx_uhid"], *ind["old"]} - {""})
    regs = src.registrations(uhids)
    page_name = ident.get("patient_name")
    if N.has_relationship(page_name) or any(N.has_relationship(n) for n in [ind["name"], *[r.get("patient_name") for r in regs]]):
        return _unlinked("relationship_name", uhid, "relationship marker in page or record name")
    agrees = N.name_agrees_v5 if fuzzy_names else N.name_agrees
    if not any(agrees(page_name, n) for n in [ind["name"], *[r.get("patient_name") for r in regs]] if n):
        return _unlinked("name_mismatch", uhid, "name differs" if N.name_tokens(page_name) else "name missing")
    age, sex = N.parse_age_sex(ident.get("age_sex"))
    for r in regs:
        g = str(r.get("gender") or "").strip()[:1].upper()
        if sex and g in ("M", "F") and g != sex: return _unlinked("name_mismatch", uhid, "sex conflict")
        ra = N.parse_registry_age(r.get("age"))
        if age is not None and ra is not None and not (ra - AGE_YOUNGER_TOLERANCE <= age <= ra + AGE_OLDER_TOLERANCE):
            return _unlinked("name_mismatch", uhid, "age conflict")
    res = _admission(src, uhids, ident, hospital_uid)
    if isinstance(res, tuple): return _unlinked(res[0], uhid, res[1])
    return Decision("linked", uhid=uhid, individual_id=ind["individual_id"], **res)
