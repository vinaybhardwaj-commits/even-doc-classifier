"""Registry + visits view used by the resolver. Built from rows (CSV/JSONL), no network.
registry rows: individual_id, kx_uhid, old_kx_uhids, name, gender, age, hospital_uid [, alt_names] [, dob] [, contact_dob] [, mobiles] [, ec_mobile] [, cg_mobile]
  contact_dob = a date of birth used ONLY for matching a DOB printed on a page; it never feeds the age rules (dob does).
  mobiles = the person's own numbers (postgres array / JSON list / text); ec_mobile / cg_mobile = a relative's number: weak evidence only (ind["rel_mobiles"]).
  dob (optional, ISO date): age is then compared at the DOCUMENT date (never today); the fixed `age` column is not used for that row.
visits rows:   uhid, encounter_id, hospital_uid, visit_type (IP|OPD|...), visit_date (or admission_date_time), discharge_date"""
from collections import defaultdict
from ..identity import normalize as N
from ..identity import match as M
from . import names as NM


class Registry:
    def __init__(self, registry_rows, visit_rows=()):
        self.inds, self.by_uhid, self.name_idx, self.ip_idx = {}, defaultdict(list), defaultdict(set), defaultdict(set)
        self.ip_any = defaultdict(set)        # ip -> individuals, any hospital
        self.by_mobile, self.by_dob = defaultdict(set), defaultdict(set)      # own mobile / dob -> individuals
        ind_rows, reg_rows = [], []
        for r in registry_rows:
            iid = str(r.get("individual_id") or "").strip()
            if not iid: raise ValueError("registry rows need individual_id; refusing to run")
            kx = (r.get("kx_uhid") or "").strip().upper()
            old = [x.strip().upper() for x in M._as_list(r.get("old_kx_uhids"))]
            names = [n for n in [r.get("name") or r.get("full_name") or "", *M._as_list(r.get("alt_names"))] if n]
            dob = N.parse_date(r.get("dob"))
            ind = {"individual_id": iid, "dob": dob, "kx_uhid": kx, "uhids": sorted({kx, *old} - {""}), "names": names,
                   "gender": str(r.get("gender") or "").strip()[:1].upper(), "age": N.parse_registry_age(r.get("age")), "age_raw": str(r.get("age") or ""), "gender_raw": str(r.get("gender") or ""),
                   "hospital_uid": r.get("hospital_uid") or "", "visits": [],
                   "cdob": N.parse_date(r.get("contact_dob")) or dob, "mobiles": set(N.parse_mobiles(r.get("mobiles"))), "rel_mobiles": set(N.parse_mobiles([r.get("ec_mobile"), r.get("cg_mobile")]))}
            self.inds[iid] = ind
            for m in ind["mobiles"]: self.by_mobile[m].add(iid)
            if ind["cdob"]: self.by_dob[ind["cdob"]].add(iid)
            ind_rows.append({"individual_id": iid, "kx_uhid": kx, "old_kx_uhids": old, "name": r.get("name") or r.get("full_name") or ""})
            reg_rows.append({"uhid": kx, "patient_name": r.get("name") or r.get("full_name") or "", "gender": r.get("gender"),
                             "age": None if dob else r.get("age"), "hospital_uid": r.get("hospital_uid")})
            for u in ind["uhids"]: self.by_uhid[u].append(iid)
            for n in names:
                for t in N.name_tokens(NM.baby_parent_name(n) or n):
                    if len(t) > 1: self.name_idx[NM.phon(t)].add(iid)
        adm_rows = []
        for v in visit_rows:
            u = str(v.get("uhid") or "").strip().upper()
            hosp = v.get("hospital_uid") or ""
            raw_start = v.get("visit_date") or v.get("admission_date_time")
            typ = str(v.get("visit_type") or "").strip().upper()
            enc = N.normalize_ip(v.get("encounter_id"), hosp)
            is_ip = typ == "IP" or (not typ and bool(enc) and not str(enc).startswith("ER"))
            start, end = N.parse_date(raw_start), N.parse_date(v.get("discharge_date"))
            rec = {"type": "IP" if is_ip else (typ or "OPD"), "ip": enc if is_ip else None, "hospital_uid": hosp, "start": start, "end": end}
            for iid in self.by_uhid.get(u, []):
                self.inds[iid]["visits"].append(rec)
                if rec["ip"]: self.ip_idx[(rec["ip"], hosp)].add(iid); self.ip_any[rec["ip"]].add(iid)
            if is_ip:
                adm_rows.append({"encounter_id": v.get("encounter_id"), "uhid": u, "hospital_uid": hosp,
                                 "admission_date_time": raw_start, "discharge_date": v.get("discharge_date")})
        self.src = M.RowsSource(ind_rows, reg_rows, adm_rows)    # for the R1 floor rule (identity.match.decide)
        self.known_uhids = set(self.by_uhid)

    @classmethod
    def from_files(cls, registry_path, visits_path=None):
        return cls(M._read_rows(registry_path), M._read_rows(visits_path))
