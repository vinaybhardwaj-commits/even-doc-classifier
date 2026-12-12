"""Cohort keys for the filing package: one `cohort` block per document (and per admission), so Pulse / chart / CDMSS / Metabase can group patients without re-reading pages.
Every key is {"value": ..., "source": ...} and nullable; the source says where it came from. Source order: KX structured data first, extracted page fields second; Even's own
groupings (membership, programme eligibility/enrolment, care-manager follow-up, surgery cases) come only from db13 exports, never from page text.
Only LINKED documents get a cohort (an unlinked / held document has no known patient, so it gets none). No model calls, no network: KX / db13 data comes from export files in --cohort-dir.

Export files in --cohort-dir (CSV, JSON list, {"rows": [...]} or JSONL; matched by filename prefix, UHID column `uhid` or `kx_uhid`):
  kx_ip_admissions*          uhid, encounter_id, admission_date_time, admission_type, encounter_type, patient_type, admit_source, treating_department_name, admitting_department_name,
                             treating_sub_department_name, current_treating_doctor, admitting_doctor, *_speciality, payer_name, payer_type, payer_group, scheme, sponsor_name
  kx_discharge_summar*       uhid, ipd_no, admission_date_time, discharge_date_time, discharge_type, treating_doctor_speciality, admitting_doctor_speciality
  kx_ot_notes*               uhid, encounter_id, surgery_name, surgeon
  even_membership*           kx_uhid, membership_id, plan_name, status, start_date, end_date, account_type (b2b|retail), corporate_name           [db13 accounts / members / dpipe_member_flat / plans: UNVERIFIED columns]
  even_programmes*           kx_uhid, programme_code, has_joined, eligible_date, joined_date, start_date, end_date                               [db13 dpipe_managed_care_pipeline]
  care_manager_calls*        kx_uhid, call_source (cdmss_care_call | post_hospital_followup), call_time (null for follow-ups), outcome, detail (TEST* rows skipped)
  surgery_cases*             kx_uhid, encounter_id (optional), case_id, procedure, status, recommendation (prescription_surgery_recommendation), appropriateness  [db13: UNVERIFIED]
A missing file means that group of keys is null with source null and is listed under `unavailable` in the coverage summary; it is never guessed."""
import collections, csv, datetime, io, json, os, re

VERSION = "cohort/1"
TYPES = ("surgical", "medical", "maternity", "daycare", "emergency")
KEYS = ("specialty", "department", "treating_doctor", "admission_type", "procedures", "diagnoses", "payer", "payer_type", "scheme", "admission_date", "discharge_date",
        "length_of_stay_days", "readmission_30d", "membership", "programme_eligible", "programme_enrolled", "care_manager_followup", "surgery_cases", "surgery_recommendations")
EVEN_GROUPS = ("membership", "programme_eligible", "programme_enrolled", "care_manager_followup", "surgery_cases", "surgery_recommendations")
NA = {"value": None, "source": "not_available"}      # the export for this group does not exist (yet): null, never guessed
SURG_SPEC = re.compile(r"\b(surg\w*|ortho\w*|urolog\w*|gyn\w*|obstet\w*|ent|otorhino\w*|ophthal\w*|plastic|vascular|cardiothoracic|laparoscop\w*|neurosurg\w*|bariatric|proctolog\w*)\b", re.I)
EXTRACT_DX = {"DISCHARGE_SUMMARY": ("diagnoses",), "PRESCRIPTION": ("diagnosis",), "CLINICAL_NOTES": ("diagnosis",)}
DX_RANK = {"DISCHARGE_SUMMARY": 0, "CLINICAL_NOTES": 1, "PRESCRIPTION": 2}
ABBR = {"lscs": "lower segment caesarean section", "tkr": "total knee replacement", "thr": "total hip replacement", "ptca": "percutaneous transluminal coronary angioplasty",
        "cabg": "coronary artery bypass graft", "tah": "total abdominal hysterectomy", "turp": "transurethral resection of prostate"}
NO_PROC = {"", "nil", "none", "na", "n/a", "no", "not applicable", "-", "medical management", "conservative", "conservative management"}


def _s(v):
    return None if v is None or (isinstance(v, float) and v != v) else (str(v).strip() or None)


def _d(v):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(v or ""))
    if not m: return None
    try: return datetime.date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError: return None


def _kv(value, source):
    if value in (None, [], {}): return {"value": None, "source": None}
    return {"value": value, "source": source}


# ---------------------------------------------------------------- export loading
def _rows(path):
    with open(path, "rb") as f: raw = f.read()
    txt = raw.decode("utf-8-sig", "replace")
    if path.endswith(".csv"): return list(csv.DictReader(io.StringIO(txt, newline="")))
    if path.endswith(".jsonl"): return [json.loads(l) for l in txt.splitlines() if l.strip()]
    d = json.loads(txt)
    if isinstance(d, dict): d = next((v for v in d.values() if isinstance(v, list)), [])
    return d


class Sources:
    """KX + db13 exports, indexed by UHID. `have` = which groups were loaded (a group not loaded is unavailable, not empty)."""
    FILES = {"adm": "kx_ip_admissions", "dsr": "kx_discharge_summar", "ot": "kx_ot_notes", "member": "even_membership", "prog": "even_programmes",
             "calls": "care_manager_calls", "sx": "surgery_cases", "rec": "surgery_recommendations"}

    def __init__(self, directory=None):
        self.by = {k: collections.defaultdict(list) for k in self.FILES}
        self.have = set()
        if directory:
            names = sorted(os.listdir(directory))
            for k, pre in self.FILES.items():
                for n in names:
                    if n.lower().startswith(pre) and n.lower().endswith((".csv", ".json", ".jsonl")):
                        for r in _rows(os.path.join(directory, n)):
                            u = (_s(r.get("uhid")) or _s(r.get("kx_uhid")) or _s(r.get("patient_uhid")) or "").upper()
                            if u: self.by[k][u].append(r)
                        self.have.add(k)

    def get(self, k, uhid): return self.by[k].get((uhid or "").upper(), [])


# ---------------------------------------------------------------- page fields
def _items(v):
    out = []
    for x in (v if isinstance(v, list) else [v] if v else []):
        if isinstance(x, dict): x = x.get("value") or x.get("name") or x.get("text") or x.get("diagnosis") or x.get("procedure")
        x = _s(x)
        if x: out.append(x)
    return out


_ICD_CM = re.compile(r"(?<![A-Za-z0-9.])([A-TV-Z][0-9][0-9AB](?:\.[0-9A-TV-Z]{1,4})?)(?![A-Za-z0-9])")
_PCS = re.compile(r"(?<![A-Za-z0-9])([0-9A-HJ-NP-Z][0-9A-HJ-NP-Z0-9]{6})(?![A-Za-z0-9])")
_SNOMED = re.compile(r"(?<![0-9])([0-9]{6,18})(?![0-9])")


def split_code(text, kind):
    """-> (name, code, system). A code is taken ONLY when it is printed in the text with its system (or, for ICD-10-CM, in brackets / dotted at the start); otherwise name only."""
    t = text.strip(); low = t.lower()
    code = system = None
    if kind == "dx":
        m = _ICD_CM.search(t)
        if m and (("icd" in low) or (("(" + m[1] + ")") in t) or (("[" + m[1] + "]") in t) or ("." in m[1] and t.startswith(m[1]))):
            code, system = m[1].upper(), "ICD-10-CM"
    else:
        if "pcs" in low:
            m = _PCS.search(t)
            if m and re.search(r"[0-9]", m[1]) and not m[1].isalpha(): code, system = m[1].upper(), "ICD-10-PCS"
        if not code and "snomed" in low:
            m = _SNOMED.search(t)
            if m: code, system = m[1], "SNOMED-CT"
    name = t
    if code:
        name = re.sub(r"icd-?10(-?(cm|pcs))?|snomed(-?ct)?|pcs", " ", name, flags=re.I)
        name = re.sub(r"[\(\[]\s*" + re.escape(code) + r"\s*[\)\]]|" + re.escape(code), " ", name, flags=re.I)
    name = re.sub(r"[\s:;\-–,]+$|^[\s:;\-–,()\[\]]+", "", re.sub(r"\s+", " ", name)).strip()
    return name, code, system


def norm_name(n):
    n = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9/ +\-]", " ", n.lower())).strip()
    return ABBR.get(n, n)


def page_terms(fields, cls, kind):
    """Diagnosis / procedure terms from one document's extracted fields -> [{name, code, system}] (deduplicated, normalised)."""
    keys = EXTRACT_DX.get(cls, ()) if kind == "dx" else (("procedure_types", "procedures", "procedure", "planned_procedure") if cls in ("DISCHARGE_SUMMARY", "CLINICAL_NOTES", "OPERATION_NOTE", "OT_NOTE", "CONSENT") else ())
    out, seen = [], set()
    for k in keys:
        for t in _items((fields or {}).get(k)):
            name, code, system = split_code(t, kind)
            nn = norm_name(name)
            if nn in NO_PROC and kind == "proc" or not nn: continue
            if (nn, code) in seen: continue
            seen.add((nn, code)); out.append({"name": nn, "code": code, "code_system": system})
    return out


def _flat(ext):
    f = (ext or {}).get("fields") or {}
    return f if isinstance(f, dict) else {}


# ---------------------------------------------------------------- admission-level keys
def kx_match(rows, enc_keys, adm_date, date_cols=("admission_date_time",), hospital_uid=None):
    """Rows of one KX table for this admission: by encounter id first, else by admission DATE (a UHID with several same-date admissions stays ambiguous -> None)."""
    if hospital_uid: rows = [r for r in rows if not _s(r.get("hospital_uid")) or _s(r.get("hospital_uid")) == hospital_uid]      # never a row of another hospital
    by_enc = [r for r in rows if enc_keys and any(_s(r.get(c)) and _s(r.get(c)).upper().replace(" ", "") in enc_keys for c in ("encounter_id", "identifier", "ipd_no", "ip", "ip_number"))]
    if by_enc: return by_enc, "encounter_id"
    if adm_date:
        by_d = [r for r in rows if any(_d(r.get(c)) == adm_date for c in date_cols)]
        if len({_s(r.get("encounter_id")) or _s(r.get("ipd_no")) or id(r) for r in by_d}) == 1: return by_d, "admission_date"
    return [], None


def classify_admission_type(kx_adm, visit_type, los, dept, procs, ot_rows, spec=None, sx_cases=()):
    """-> (value, source). KX text first, then derived from the visit / department / procedures. Never from a guess about the patient."""
    txt = " ".join(str(kx_adm.get(k) or "") for k in ("admission_type", "encounter_type", "patient_type", "admit_source")).lower() if kx_adm else ""
    pairs = (("emergency", ("emergency", "casualty", "trauma", "er_admission")), ("maternity", ("matern", "obstet", "deliver", "labour", "labor")), ("daycare", ("day care", "daycare", "day-care", "day case")), ("surgical", ("surg", "operative")), ("medical", ("medical",)))
    for t, ws in pairs:
        if any(w in txt for w in ws): return t, "kx_ip_admissions"
    if (visit_type or "").upper() == "ER": return "emergency", "derived:visit_type=ER"
    dl = (dept or "").lower()
    if any(w in dl for w in ("obstet", "matern", "labour", "labor")) or any(any(w in p["name"] for w in ("caesarean", "cesarean", "delivery", "lscs")) for p in procs): return "maternity", "derived:department_or_procedure"
    if ot_rows or procs or sx_cases: return "surgical", "derived:ot_note" if ot_rows else "derived:surgery_case" if sx_cases else "derived:procedure"
    if los == 0 and (visit_type or "").upper() == "IP": return "daycare", "derived:same_day_ip"
    if kx_adm and not SURG_SPEC.search(f"{dept or ''} {spec or ''}"): return "medical", "derived:kx_no_procedure_nonsurgical_dept"      # "medical" only when KX has the admission, nothing surgical/maternity/daycare shows AND the department is not a surgical one; visits alone prove nothing
    return None, None


def readmission(uhid, adm, visits_by_uhid, enc):
    """From the IP visits of the same UHID (KX): is this stay within 30 days of the previous discharge, and was it followed by another stay within 30 days."""
    if not adm: return None
    ip = [(a, b, e) for a, b, e in visits_by_uhid.get((uhid or "").upper(), ()) if e != enc]
    prior = [(adm - b).days for a, b, e in ip if b and 0 <= (adm - b).days <= 30 and a < adm and b <= adm]
    dis_me = next((b for a, b, e in visits_by_uhid.get((uhid or "").upper(), ()) if e == enc), None)
    nxt = [(a - dis_me).days for a, b, e in ip if dis_me and a >= dis_me and (a - dis_me).days <= 30 and a > adm] if dis_me else []
    return {"is_readmission": bool(prior), "days_since_previous_discharge": min(prior) if prior else None, "readmitted_within_30d": bool(nxt) if dis_me else None}


def _member_row(rows, adm):
    """One Even membership row for the admission. The export has NO start/end dates, only `member_created` and the status NOW, so membership AT admission is decided only where it can be:
    created after the admission -> not a member then; created on/before and status ACTIVE now -> member (basis recorded); anything else -> undetermined (None)."""
    best = None
    for r in rows:
        cr = _d(r.get("member_created") or r.get("created_at")); st = (_s(r.get("status")) or "").upper()
        if adm and cr and cr > adm: state = False
        elif adm and cr and st == "ACTIVE": state = True
        else: state = None
        rank = (state is True, st == "ACTIVE", str(cr or ""))
        if best is None or rank > best[0]: best = (rank, r, state)
    return best


def even_groups(src, uhid, adm, dis, enc_keys, n_adm=None, prev_dis=None, only=None):
    """Membership / programmes / care-manager / surgery cases / surgery recommendations from db13 exports only. A group whose export is not loaded is null with source not_available."""
    out = {}
    if only is None: only = set(EVEN_GROUPS)
    if "member" in src.have:
        rows = src.get("member", uhid); best = _member_row(rows, adm) if rows else None
        if not best: out["membership"] = {"value": None, "source": None}
        else:
            _, r, state = best
            at = _s(r.get("account_type")); at = at.lower() if at else None
            out["membership"] = {"value": {"is_member_at_admission": state, "basis": "created_before_admission_and_active_now" if state else "created_after_admission" if state is False else "undetermined (export has status now, no start/end dates)",
                                           "plan_name": _s(r.get("plan") or r.get("plan_name")), "status_now": _s(r.get("status")), "account_type": at if at in ("b2b", "retail") else None,
                                           "b2b_corporate": bool(_s(r.get("corporate_id")) or _s(r.get("corporate_name"))) if at == "b2b" else None, "relation_to_primary": _s(r.get("relation_to_primary")),
                                           "membership_id": _s(r.get("membership_id")), "member_created": str(_d(r.get("member_created"))) if _d(r.get("member_created")) else None, "rows_for_patient": len(rows)}, "source": "db13:members"}
    else: out["membership"] = dict(NA)
    if "prog" in src.have:
        el, en = [], []
        for r in src.get("prog", uhid):
            name = _s(r.get("programme_code") or r.get("programme") or r.get("pathway"))
            if not name or not adm: continue
            joined = (_s(r.get("has_joined")) or "").lower() == "true"
            if joined:
                j, st, e = _d(r.get("joined_date")), _d(r.get("start_date")), _d(r.get("end_date")); s0 = st or j
                if s0 and s0 <= adm and (e is None or adm <= e): en.append({"programme": name, "joined_date": str(j) if j else None, "start_date": str(st) if st else None, "end_date": str(e) if e else None})
            else:
                ed = _d(r.get("eligible_date"))
                if ed and ed <= adm: el.append({"programme": name, "eligible_date": str(ed)})       # eligibility known on/before the admission date (not joined)
        srcn = "db13:dpipe_managed_care_pipeline"
        out["programme_eligible"] = _kv(sorted(el, key=lambda x: x["programme"]), srcn); out["programme_enrolled"] = _kv(sorted(en, key=lambda x: x["programme"]), srcn)
    else: out["programme_eligible"] = dict(NA); out["programme_enrolled"] = dict(NA)
    if "calls" in src.have:
        rows = [r for r in src.get("calls", uhid) if not (_s(r.get("detail")) or "").upper().startswith("TEST")]      # test rows are not follow-up
        cdm = [r for r in rows if (_s(r.get("call_source")) or "") == "cdmss_care_call"]; fu = [r for r in rows if (_s(r.get("call_source")) or "post_hospital_followup") == "post_hospital_followup"]
        in30 = [r for r in cdm if _d(r.get("call_time")) and dis and dis < _d(r.get("call_time")) <= dis + datetime.timedelta(days=30)] if dis else []
        done = [r for r in fu if (_s(r.get("outcome")) or "UNKNOWN").upper() != "UNKNOWN"]
        undated = bool(fu) and not any(_d(r.get("call_time")) for r in fu)
        sole = bool(enc_keys) and n_adm is not None and n_adm <= 1      # needs a resolved encounter of our own
        # post-hospital follow-up rows carry no date: they are tied to an admission only when it is the patient's sole known admission, else the answer is undetermined (None)
        pf = None if (fu and undated and not sole) else bool(fu)
        out["care_manager_followup"] = {"value": {"recorded": True if in30 else pf, "cdmss_calls_within_30d_after_discharge": len(in30) if dis and cdm else None,
                                                  "post_hospital_followup_present": pf, "post_hospital_followup_completed": (bool(done) if pf else None) if pf is not None else None,
                                                  "matched_by": "cdmss_call_time" if in30 else "sole_admission" if fu and sole else "ambiguous_undated" if fu else None, "patient_followup_rows": len(fu)},
                                        "source": "db13:care_manager_calls"}
    else: out["care_manager_followup"] = dict(NA)
    if "sx" in src.have:
        hits = []
        for r in src.get("sx", uhid):
            a0, a1 = _d(r.get("admission__admitted_at")), _d(r.get("admission__discharged_at")); pl = _d(r.get("planned_surgery_date"))
            if a0 and adm and (a0 == adm or (a1 and a0 <= adm <= a1)): m = "admitted_at"
            elif not a0 and pl and adm and adm <= pl <= (dis or adm): m = "planned_surgery_date"
            else: continue
            hits.append({"case_id": _s(r.get("case_id")), "case_type": _s(r.get("case_type")), "procedure": _s(r.get("procedure_name") or r.get("procedure")), "diagnosis": _s(r.get("diagnosis_name")), "status": _s(r.get("status")),
                         "urgency": _s(r.get("urgency")), "payer_type": _s(r.get("financial__payer_type")), "matched_by": m})
        out["surgery_cases"] = _kv(sorted(hits, key=lambda h: str(h["case_id"])), "db13:surgery_cases")
    else: out["surgery_cases"] = dict(NA)
    if "rec" in src.have:
        hits = []
        for r in src.get("rec", uhid):
            pd = _d(r.get("prescription_date"))
            if not (adm and pd and 0 <= (adm - pd).days <= 30 and (prev_dis is None or pd > prev_dis)): continue      # written in the 30 days up to THIS admission and after the previous stay ended (not a previous stay's prescription)
            ans = {k: _s(r.get(k)) for k in ("surgery_recommended", "surgery_type", "surgery_likely", "surgery_likely_type", "admission_recommended", "admission_type")}
            if not any(ans.values()): continue                                         # many rows are all-null: not a recommendation
            hits.append({"prescription_date": str(pd), "days_before_admission": (adm - pd).days, **ans})
        out["surgery_recommendations"] = _kv(sorted(hits, key=lambda h: h["prescription_date"]), "db13:prescription_surgery_recommendation")
    else: out["surgery_recommendations"] = dict(NA)
    return {k: v for k, v in out.items() if k in only}


def merge_visit(rows):
    """Duplicate visits.csv rows of one encounter -> one: earliest admission time, latest non-empty discharge."""
    adm = min((r for r in rows if r.get("visit_date") or r.get("admission_date_time")), key=lambda r: str(r.get("visit_date") or r.get("admission_date_time")), default=rows[0])
    dis = max((str(r["discharge_date"]) for r in rows if _s(r.get("discharge_date"))), default="")
    return {**adm, "discharge_date": dis}


def visit_index(visits):
    """{uhid: [(admission date, discharge date, encounter)]} for IP visits only (ER and OPD are not admissions)."""
    ix = collections.defaultdict(list)
    for (u, enc), v in visits.items():
        if str(v.get("visit_type") or "").upper() != "IP": continue
        a = _d(v.get("visit_date") or v.get("admission_date_time")); b = _d(v.get("discharge_date"))
        if a: ix[u].append((a, b, enc))
    return ix


def admission_cohort(kx_uhid, enc, visit, vix, src, docs_terms=None, hospital_uid=None, asof=None):
    """Cohort of one admission. `visit` = the visits.csv row (KX encounter) or None; `docs_terms` = [(cls, dx terms, proc terms)] of the linked documents of this admission."""
    uhid = (kx_uhid or "").upper()
    enc_keys = {str(enc).upper().replace(" ", "")} if enc and enc != "pre_kx_altius" else set()
    if not enc_keys:
        # no resolved encounter (none, or pre-KX): patient-level keys only (membership / programmes, as of the document date); every admission-scoped key stays null
        c = {k: {"value": None, "source": None} for k in KEYS}
        c.update(even_groups(src, uhid, _d(asof), None, set(), None, None, only={"membership", "programme_eligible", "programme_enrolled"}))
        for k in ("care_manager_followup", "surgery_cases", "surgery_recommendations"):
            if not (src.have >= {"calls"} if k == "care_manager_followup" else src.have >= {"sx"} if k == "surgery_cases" else src.have >= {"rec"}): c[k] = dict(NA)
        c["_match"] = {"kx_admission_matched_by": None, "scope": "patient_level"}
        return c
    adm = _d((visit or {}).get("visit_date") or (visit or {}).get("admission_date_time")); dis = _d((visit or {}).get("discharge_date"))
    kadm, by = kx_match(src.get("adm", uhid), enc_keys, adm, hospital_uid=hospital_uid) if "adm" in src.have else ([], None)
    ka = kadm[0] if kadm else {}
    kdsr, _ = kx_match(src.get("dsr", uhid), enc_keys, adm, ("admission_date_time",), hospital_uid) if "dsr" in src.have else ([], None)
    kot, _ = kx_match(src.get("ot", uhid), enc_keys, adm, ("created_at", "g_creation_time"), hospital_uid) if "ot" in src.have else ([], None)
    kd = kdsr[0] if kdsr else {}
    adm = adm or _d(ka.get("admission_date_time")) or _d(kd.get("admission_date_time")); dis = dis or _d(kd.get("discharge_date_time"))
    a_src = "visits" if visit and (visit.get("visit_date") or visit.get("admission_date_time")) else "kx_ip_admissions" if ka.get("admission_date_time") else "kx_discharge_summary_records" if kd.get("admission_date_time") else None
    los = (dis - adm).days if adm and dis and dis >= adm else None
    c = {"admission_date": _kv(str(adm) if adm else None, a_src), "discharge_date": _kv(str(dis) if dis else None, "visits" if visit and visit.get("discharge_date") else "kx_discharge_summary_records" if kd.get("discharge_date_time") else None),
         "length_of_stay_days": _kv(los, "derived:dates")}
    c["length_of_stay_days"]["source"] = "derived:dates" if los is not None else None
    dept = _s(ka.get("treating_department_name")) or _s(ka.get("admitting_department_name")); d_src = "kx_ip_admissions" if dept else None
    c["department"] = _kv(dept or _s(ka.get("treating_sub_department_name")), d_src or ("kx_ip_admissions" if _s(ka.get("treating_sub_department_name")) else None))
    spec = _s(ka.get("current_treating_doctor_speciality")) or _s(ka.get("admitting_doctor_speciality")); s_src = "kx_ip_admissions" if spec else None
    if not spec:
        spec = _s(kd.get("treating_doctor_speciality")) or _s(kd.get("admitting_doctor_speciality")); s_src = "kx_discharge_summary_records" if spec else None
    c["specialty"] = _kv(spec, s_src)
    doc = _s(ka.get("current_treating_doctor")) or _s(ka.get("admitting_doctor")); c["treating_doctor"] = _kv(doc, "kx_ip_admissions")
    pay = _s(ka.get("payer_name")) or _s(ka.get("sponsor_name")); c["payer"] = _kv(pay, "kx_ip_admissions")
    c["scheme"] = _kv(_s(ka.get("scheme")), "kx_ip_admissions")
    c["payer_type"] = _kv(_s(ka.get("payer_type")), "kx_ip_admissions")
    procs, dxs = [], []
    seen = set()
    for r in kot:
        n = _s(r.get("surgery_name"))
        if n and norm_name(n) not in NO_PROC and ("p", norm_name(n)) not in seen: seen.add(("p", norm_name(n))); procs.append({"name": norm_name(n), "code": None, "code_system": None, "source": "kx_ot_notes"})
    for cls, dx, pr, label in sorted(docs_terms or [], key=lambda t: DX_RANK.get(t[0], 9)):
        for t in pr:
            if ("p", t["name"]) not in seen: seen.add(("p", t["name"])); procs.append({**t, "source": f"page_fields:{label}"})
        for t in dx:
            if ("d", t["name"]) not in seen: seen.add(("d", t["name"])); dxs.append({**t, "source": f"page_fields:{label}"})
    c["procedures"] = {"value": procs or None, "source": "+".join(sorted({p["source"].split(":")[0] for p in procs})) if procs else None}
    c["diagnoses"] = {"value": dxs or None, "source": "page_fields" if dxs else None}
    rd = readmission(uhid, adm, vix, enc)
    c["readmission_30d"] = {"value": rd, "source": "visits" if rd else None}
    norm = lambda e: str(e).upper().replace(" ", "")
    known = {norm(e) for _, _, e in vix.get(uhid, ())} | {norm(e) for r in src.get("adm", uhid) if (_s(r.get("patient_type")) or "IP").upper() != "ER" for e in [_s(r.get("encounter_id")) or _s(r.get("identifier"))] if e} \
        | {norm(r["ipd_no"]) for r in src.get("dsr", uhid) if _s(r.get("ipd_no"))} | enc_keys      # known admissions of this UHID: visits, KX admissions, KX discharge records (any hospital), this one
    prev_dis = max((b for a, b, e in vix.get(uhid, ()) if e != enc and b and adm and b <= adm), default=None)
    ev = even_groups(src, uhid, adm, dis, enc_keys, len(known), prev_dis); c.update(ev)
    sxs = (ev["surgery_cases"]["value"] or []) if ev["surgery_cases"]["source"] != "not_available" else []
    for h in sxs:                                                       # a surgery case that was admitted for THIS admission supplies procedure / diagnosis names (db13), after KX and before page text
        if h["procedure"] and ("p", norm_name(h["procedure"])) not in seen: seen.add(("p", norm_name(h["procedure"]))); procs.insert(len([p for p in procs if p["source"] != "db13:surgery_cases" and not p["source"].startswith("page_fields")]), {"name": norm_name(h["procedure"]), "code": None, "code_system": None, "source": "db13:surgery_cases"})
        if h["diagnosis"] and ("d", norm_name(h["diagnosis"])) not in seen: seen.add(("d", norm_name(h["diagnosis"]))); dxs.insert(0, {"name": norm_name(h["diagnosis"]), "code": None, "code_system": None, "source": "db13:surgery_cases"})
    c["procedures"] = {"value": procs or None, "source": "+".join(sorted({p["source"].split(":")[0] for p in procs})) if procs else None}
    c["diagnoses"] = {"value": dxs or None, "source": "+".join(sorted({d["source"].split(":")[0] for d in dxs})) if dxs else None}
    t, ts = classify_admission_type(ka, (visit or {}).get("visit_type"), los, dept, procs, kot, spec, [h for h in sxs if (h["case_type"] or "").upper() != "MEDICAL_MANAGEMENT" and (h["status"] or "").upper() != "CANCELLED"])
    c["admission_type"] = _kv(t, ts)
    c["_match"] = {"kx_admission_matched_by": by}
    return c


def doc_cohort(adm_c, cls, fields, form_label):
    """Document cohort = the admission's keys, with this document's own page-field diagnoses / procedures when it has any (more specific than the admission aggregate)."""
    c = {k: v for k, v in adm_c.items() if not k.startswith("_")}
    dx, pr = page_terms(fields, cls, "dx"), page_terms(fields, cls, "proc")
    if dx: c["diagnoses"] = {"value": [{**t, "source": f"page_fields:{form_label}"} for t in dx], "source": "page_fields"}
    if pr: c["procedures"] = {"value": [{**t, "source": f"page_fields:{form_label}"} for t in pr], "source": "page_fields"}
    return {"version": VERSION, **c}


# ---------------------------------------------------------------- index + coverage
def _flatten(c):
    """Cohort block -> [(key, value)] pairs for grouping (one row per diagnosis / procedure / programme)."""
    out = []
    for k in KEYS:
        kv = c.get(k) or {}; v = kv.get("value")
        if v is None: continue
        if k in ("diagnoses", "procedures"): out += [(k[:-1] if k == "procedures" else "diagnosis", (t["code"] + " " if t.get("code") else "") + t["name"]) for t in v]
        elif k in ("programme_eligible", "programme_enrolled"): out += [(k, p["programme"]) for p in v]
        elif k == "surgery_cases": out += [("surgery_case_status", p.get("status") or "recorded") for p in v] + [("surgery_case_type", p.get("case_type") or "unknown") for p in v]
        elif k == "membership":
            st = v.get("is_member_at_admission"); out += [("membership_at_admission", "member" if st else "not_member" if st is False else "undetermined"), ("membership_plan", v.get("plan_name") or "unknown"), ("account_type", v.get("account_type") or "unknown")]
        elif k == "surgery_recommendations": out += [("surgery_recommended", h.get("surgery_recommended") or "unanswered") for h in v]
        elif k == "care_manager_followup": out.append(("care_manager_followup", "recorded" if v.get("recorded") else "none"))
        elif k == "readmission_30d": out += [("readmission_30d", "yes" if v.get("is_readmission") else "no")]
        elif k == "length_of_stay_days": out.append(("length_of_stay_days", str(v)))
        elif k in ("admission_date", "discharge_date"): continue
        else: out.append((k, str(v)))
    return out


def index_rows(rows):
    """manifest rows (linked ones carry `cohort`) -> index rows (cohort_key, cohort_value, admission_key, doc_id). admission_key = <kx_uhid>|<encounter>."""
    out = []
    for r in rows:
        c = r.get("cohort")
        if not c: continue
        enc = (r.get("admission") or {}).get("encounter_id"); ak = f"{r.get('kx_uhid') or ''}|{enc}" if enc and enc != "pre_kx_altius" else ""      # no resolved encounter: no admission key, never a shared one
        for k, v in _flatten(c): out.append((k, v, ak, r["doc_id"]))
    return sorted(out)


def index_csv(rows):
    buf = io.StringIO(newline=""); w = csv.writer(buf, lineterminator="\n"); w.writerow(["cohort_key", "cohort_value", "admission_key", "doc_id", "level"])
    seen_adm = set()
    for k, v, ak, did in index_rows(rows):
        w.writerow([k, v, ak, did, "document"])
        if ak and (k, v, ak) not in seen_adm: seen_adm.add((k, v, ak)); w.writerow([k, v, ak, "", "admission"])
    return buf.getvalue().encode("utf-8")


def coverage(rows, src):
    """Per-key coverage over linked documents and over distinct admissions (counts of non-null values)."""
    docs = [r for r in rows if r.get("cohort")]
    adm = {}
    for r in docs:
        enc = (r.get("admission") or {}).get("encounter_id")
        if enc and enc != "pre_kx_altius": adm[(r.get("kx_uhid"), enc)] = r["cohort"]      # admissions = documents with a resolved encounter only
    def cov(cs): return {k: sum(1 for c in cs if (c.get(k) or {}).get("value") not in (None, [], {})) for k in KEYS}
    docs_c = [r["cohort"] for r in docs]
    srcs = collections.defaultdict(collections.Counter)
    for c in adm.values():
        for k in KEYS:
            s = (c.get(k) or {}).get("source")
            if s: srcs[k][s] += 1
    return {"documents": len(docs), "admissions": len(adm), "by_key_documents": cov(docs_c), "by_key_admissions": cov(list(adm.values())), "sources": {k: dict(v) for k, v in srcs.items()},
            "unavailable_exports": sorted(set(Sources.FILES) - src.have)}
