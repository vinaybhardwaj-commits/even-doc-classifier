"""Candidate generation and Fellegi-Sunter style scoring of (file, candidate). Weights come from config."""
from datetime import timedelta
from ..identity import normalize as N
from . import uhid as U, names as NM, newborn as NB, contact as CT


def gen_candidates(ev, reg, cfg, sibling_ids=()):
    """-> {individual_id: set(sources)}. Sources: uhid_exact, uhid_near, ip, sibling, name. Never alone-sufficient."""
    c = {}
    def add(iid, src): c.setdefault(iid, set()).add(src)
    for u in ev["uhids"]:
        for iid in reg.by_uhid.get(u, []): add(iid, "uhid_exact")
    for raw in ev["uhid_raw"]:
        for u in U.near_misses(raw, reg.known_uhids, cfg["near_miss_max_ops"], cfg["near_miss_min_digits"]):
            for iid in reg.by_uhid.get(u, []): add(iid, "uhid_near")
    for ip in ev["ips"]:
        for iid in reg.ip_idx.get((ip, ev["hospital_uid"]), ()) if ev["hospital_uid"] else \
                   [i for (k, h), s in reg.ip_idx.items() if k == ip for i in s]:
            add(iid, "ip")
    for iid in sibling_ids: add(iid, "sibling")
    for iid in CT.candidates(ev, reg): add(iid, "contact")
    toks = [t for t in N.name_tokens(NM.baby_parent_name(ev["name"]) or ev["name"]) if len(t) > 1]
    if toks:
        hits = {}
        for t in toks:
            for iid in reg.name_idx.get(NM.phon(t), ()): hits[iid] = hits.get(iid, 0) + 1
        need = 2 if len(toks) > 1 else 1
        ranked = sorted((i for i, n in hits.items() if n >= need), key=lambda i: (-hits[i], i))
        for iid in ranked[:cfg["max_name_candidates"]]: add(iid, "name")
    return c


def _name_feature(ev, ind, cfg):
    """-> (label, sim, weight_key). Relationship markers never count as a name match for the adult."""
    w = cfg["w"]
    page_names = ev["names"] or ([ev["name"]] if ev["name"] else [])
    if not page_names: return "missing", None, None
    best, rel_seen = None, False
    for pn in page_names:
        for rn in ind["names"]:
            p_baby, r_baby = NM.is_baby(pn), NM.is_baby(rn)
            if p_baby and r_baby:      # a baby page may agree only with a baby record, on the parent-name part
                s = NM.similarity(NM.baby_parent_name(pn), NM.baby_parent_name(rn))
                lab = "baby_agree"
            elif N.has_relationship(pn) or N.has_relationship(rn) or p_baby or r_baby:
                rel_seen = True; continue
            else:
                s, lab = NM.similarity(pn, rn), "match"
            if s is not None and (best is None or s > best[1]): best = (lab, s)
    if cfg.get("name_fuzzy_v5") and not (best and best[1] >= cfg["name_agree_sim"] and best[0] == "match"):
        for pn in page_names:      # v5 rule: plain (non-baby, non-relationship) names only
            if any(N.name_agrees_v5(pn, rn) and not NM.is_baby(pn) and not NM.is_baby(rn) for rn in ind["names"]):
                return "agree", max(best[1] if best and best[1] is not None else 0.0, cfg["name_agree_sim"]), "name_agree"
    if best is None:
        return ("rel_mismatch", None, "name_rel_mismatch") if rel_seen else ("missing", None, None)
    lab, s = best
    if s >= cfg["name_agree_sim"]: return ("agree" if lab == "match" else "baby_agree"), s, "name_agree"
    if s >= cfg["name_weak_sim"]: return "weak", s, "name_weak"
    if s < cfg["name_disagree_sim"]: return "disagree", s, "name_disagree"
    return "weak", s, None


def is_ah(ind):
    """Altius-era registry person (kx_uhid AHyyyy/nnnnnn): their pre-2025 admissions are not in KX."""
    return str(ind.get("kx_uhid") or "").startswith("AH")


def age_at(dob, d): return (d - dob).days / 365.25


def age_check(ev, ind, cfg):
    """-> (ok|None, note). With a dob the registry age is computed at each document date (never today); no document date
    or no page age -> None (not compared). Without a dob the fixed registry age is used with the asymmetric tolerances."""
    if ev["age"] is None: return None, ""
    if ind.get("dob"):
        if not ev["dates"]: return None, ""
        tol = cfg.get("dob_age_tolerance", 2.0)
        ages = [age_at(ind["dob"], d) for d in ev["dates"]]
        ok = any(abs(ev["age"] - a) <= tol for a in ages)
        return ok, f"page {ev['age']:.0f} dob-age {min(ages):.0f}"
    if ind["age"] is None: return None, ""
    ok = ind["age"] - cfg["age_younger_tolerance"] <= ev["age"] <= ind["age"] + cfg["age_older_tolerance"]
    return ok, f"page {ev['age']:.0f} reg {ind['age']:.0f}"


def effective_age(ev, ind):
    """Registry age for the baby/adult gates. With a dob: age at the earliest document date (today when the file has no date); a
    dob never leaves the age blank."""
    if ind.get("dob"):
        from datetime import date
        return age_at(ind["dob"], min(ev["dates"]) if ev["dates"] else date.today())
    return ind["age"]


def admission_for(ev, ind, cfg):
    """Pick the visit this document belongs to. -> {admission_ip, admission_match_by, flags}.
    match_by: ip_number | date_window (IP admission) | visit_date (OPD / older visit) | none."""
    flags, visits = [], ind["visits"]
    ip_visits = [v for v in visits if v["ip"]]
    sl = timedelta(days=cfg["ip_date_slack_days"])
    # outside reports (no Even page): pre-admission workup / late reports are normal -> wider window
    before = timedelta(days=cfg["outside_days_before_admission"]) if ev["outside"] else sl
    after = timedelta(days=cfg["outside_days_after_discharge"]) if ev["outside"] else sl
    def in_win(v, d): return v["start"] and d >= v["start"] - before and (v["end"] is None or d <= v["end"] + after)
    for ip in ev["ips"]:
        hits = [v for v in ip_visits if v["ip"] == ip and (not ev["hospital_uid"] or v["hospital_uid"] in ("", ev["hospital_uid"]))]
        if len({(v["ip"], v["hospital_uid"]) for v in hits}) == 1:
            v = hits[0]
            if ev["dates"] and v["start"] and not any(in_win(v, d) for d in ev["dates"]):
                flags.append("ip_date_mismatch"); continue
            return {"admission_ip": v["ip"], "admission_match_by": "ip_number", "flags": flags}
    if ev["ips"]: flags.append("ip_not_matched")
    for d in ev["dates"]:
        wins = [v for v in ip_visits if in_win(v, d) and v["end"] is not None]
        if len({v["ip"] for v in wins}) == 1 and len({v["ip"] for v in ip_visits if in_win(v, d)}) == 1:
            return {"admission_ip": wins[0]["ip"], "admission_match_by": "date_window", "flags": flags}
    osl = timedelta(days=cfg["opd_date_slack_days"])
    for d in ev["dates"]:
        vh = [v for v in visits if not v["ip"] and v["start"] and abs((d - v["start"]).days) <= osl.days]
        if vh and not any(in_win(v, d) for v in ip_visits): return {"admission_ip": None, "admission_match_by": "visit_date", "flags": flags}
    if cfg.get("admission_single_no_date") and not ev["dates"] and not ev["ips"] and len({v["ip"] for v in ip_visits}) == 1 and len(ip_visits) == 1:
        return {"admission_ip": ip_visits[0]["ip"], "admission_match_by": "only_admission_no_date", "flags": flags + ["admission_assumed"]}
    if is_ah(ind) and not ip_visits:        # Altius era: the admission is simply not in KX; the patient link stands
        return {"admission_ip": None, "admission_match_by": "pre_kx_altius", "flags": flags + ["pre_kx_altius"]}
    return {"admission_ip": None, "admission_match_by": "none", "flags": flags}


def score_candidate(ev, ind, how, cfg, sibling_agree=False, reg=None):
    w, parts, blocks = cfg["w"], [], []
    ev = NB.view(ev, ind, cfg)                 # newborn pages of THIS mother are not a different patient (see newborn.py)
    def add(feat, key, note=""):
        parts.append({"feature": feat, "weight": w[key], "note": note})
    anchor, exact_uhid, age_ok, sex_ok, indel = False, False, False, False, False
    # --- UHID ---
    if ev["uhids"] or ev["uhid_raw"]:
        if any(u in ind["uhids"] for u in ev["uhids"]):
            add("uhid", "uhid_exact", "exact"); anchor = exact_uhid = True
        else:
            best = None
            for raw in ev["uhid_raw"]:
                pb = U.parse(raw)
                for u, ops in U.near_misses(raw, set(ind["uhids"]), cfg["near_miss_max_ops"], cfg["near_miss_min_digits"]).items():
                    ind_len = len(u) - len(pb[0]) != len(pb[1]) if pb else False      # dropped / doubled digit
                    if best is None or (ops, ind_len) < (best, indel): best, indel = ops, ind_len
            if best is not None:
                add("uhid", "uhid_confusable_1" if best <= 1 else "uhid_confusable_2", f"confusable ops={best}"); anchor = True
            else: add("uhid", "uhid_far", "page UHID not this patient")
    # --- name ---
    lab, sim, key = _name_feature(ev, ind, cfg)
    if key: add("name", key, f"{lab} sim={sim if sim is None else round(sim, 2)}")
    name_ok = lab in ("agree", "baby_agree")
    # --- baby / mother hard blocks ---
    cand_baby = any(NM.is_baby(n) for n in ind["names"])
    ind_age = effective_age(ev, ind)
    if ev["baby"] and not cand_baby and (ind_age is None or ind_age >= 2): blocks.append("baby_page_vs_adult_record")
    if not ev["baby"] and cand_baby and ev["age"] is not None and ev["age"] >= 14: blocks.append("adult_page_vs_baby_record")
    # --- age / sex ---
    ok, note = age_check(ev, ind, cfg)
    if ok is not None:
        add("age", "age_agree" if ok else "age_disagree", note); age_ok = ok
        if not ok and is_ah(ind): blocks.append("ah_age_contradiction")       # Altius link: age may not contradict (>2 y at document date)
    if ev["sex"] and ind["gender"] in ("M", "F"):
        sex_ok = ev["sex"] == ind["gender"]; add("sex", "sex_agree" if sex_ok else "sex_disagree")
        if not sex_ok and is_ah(ind): blocks.append("ah_sex_contradiction")
    # --- IP number ---
    if ev["ips"]:
        ip_visits = [v for v in ind["visits"] if v["ip"]]
        if any(v["ip"] in ev["ips"] for v in ip_visits): add("ip", "ip_match", ",".join(ev["ips"]))
        elif ip_visits and not is_ah(ind): add("ip", "ip_no_match")      # an Altius-era IP number is not in KX: no penalty
        elif not is_ah(ind): add("ip", "ip_no_visits")
    ip_anchor = bool(ev["ips"]) and any(p["feature"] == "ip" and p["weight"] > 0 for p in parts)
    # --- date vs all visits (admissions AND OPD / older visits) ---
    if ev["dates"] and ind["visits"]:
        adm = admission_for(ev, ind, cfg)
        if adm["admission_match_by"] in ("ip_number", "date_window"): add("date", "date_in_ip_window", adm["admission_match_by"])
        elif adm["admission_match_by"] == "visit_date": add("date", "date_in_visit", "opd/older visit")
        else:
            first = min((v["start"] for v in ind["visits"] if v["start"]), default=None)
            if first and all(d < first - timedelta(days=cfg["ip_date_slack_days"]) for d in ev["dates"]): add("date", "date_before_first_visit")
            else: add("date", "date_no_match")
    # --- name + date anchor (the adjudication run's rule): name agrees AND a document date is inside a visit window
    # (+-name_date_days_even around any Even visit; outside reports use the wider pre/post-admission window)
    name_date = False
    if name_ok and ev["dates"] and ind["visits"]:
        b = timedelta(days=cfg["outside_days_before_admission"] if ev["outside"] else cfg["name_date_days_even"])
        a = timedelta(days=cfg["outside_days_after_discharge"] if ev["outside"] else cfg["name_date_days_even"])
        name_date = any(v["start"] and d >= v["start"] - b and d <= (v["end"] or v["start"]) + a for v in ind["visits"] for d in ev["dates"])
    # --- date of birth / mobile read on the page (see contact.py) ---
    strong_c, contact_anchor = CT.strong(ev, ind), False
    if strong_c:
        add("contact", "contact_strong", "+".join(strong_c))
        if len(strong_c) > 1: add("contact", "contact_both", "dob+mobile")
        contact_anchor = age_ok is not False and sex_ok is not False and not blocks
    elif CT.weak(ev, ind): add("contact", "contact_weak", "relative's mobile")
    cveto = CT.veto(ev, ind, reg)
    if cveto: add("contact", "contact_other_person", cveto); blocks.append(cveto)
    # --- hospital ---
    if ev["hospital_uid"]:
        hs = {v["hospital_uid"] for v in ind["visits"] if v["hospital_uid"]} | ({ind["hospital_uid"]} - {""})
        if hs: add("hospital", "hospital_agree" if ev["hospital_uid"] in hs else "hospital_disagree")
    if sibling_agree: add("sibling", "sibling_agree", "sibling files link here")
    return {"individual_id": ind["individual_id"], "uhid": ind["kx_uhid"], "score": round(sum(p["weight"] for p in parts), 3),
            "parts": parts, "anchor": anchor or ip_anchor or contact_anchor, "page_anchor": anchor or ip_anchor or contact_anchor, "contact_anchor": contact_anchor and not (anchor or ip_anchor), "exact_uhid": exact_uhid, "indel": indel, "age_ok": age_ok, "sex_ok": sex_ok, "ip_anchor": ip_anchor,
            "date_ok": any(p["feature"] == "date" and p["weight"] > 0 for p in parts), "pre_kx": is_ah(ind) and not any(v["ip"] for v in ind["visits"]), "name_ok": name_ok, "name_date": name_date, "name_label": lab, "blocks": blocks, "sources": sorted(how), "newborn_pages": ev.get("newborn_pages", [])}


def rank(ev, reg, cfg, sibling_ids=()):
    """-> candidates sorted best first, each with score / parts / gates."""
    gen = gen_candidates(ev, reg, cfg, sibling_ids)
    out = [score_candidate(ev, reg.inds[i], how, cfg, sibling_agree=i in sibling_ids, reg=reg) for i, how in gen.items()]
    out.sort(key=lambda c: (-c["score"], c["individual_id"]))
    return out


def corroborated(c, cfg):
    """A UHID read that is not exact (OCR-confusable, or a dropped/doubled digit) is an anchor only with corroboration:
    an IP match or a date agreeing with a visit; a length-change match needs the IP number (a short read reaches hundreds
    of neighbours in a dense registry). Used by R2 and by the R4 candidate filter."""
    if not cfg.get("confusable_needs_ip_or_date") or c["exact_uhid"] or c["ip_anchor"]: return True
    if c.get("contact_anchor"): return True         # DOB / own mobile + name token, with name, age and sex gates passed (contact.py)
    if not c["page_anchor"]: return True            # name/sibling-only candidates are handled by the anchor gate
    if c.get("pre_kx") and c["name_ok"] and not c["indel"]: return True    # Altius: no KX visit can corroborate; the agreeing name does (age/sex gates are hard blocks)
    return c["date_ok"] and not c["indel"]


def r2_verdict(cands, cfg):
    """Apply T_link / T_margin and the gates. Hard-blocked candidates are excluded before ranking."""
    live = [c for c in cands if not c["blocks"]]
    if not live:
        return {"link": False, "reason": ("blocked:" + cands[0]["blocks"][0]) if cands else "no_candidates", "top": None, "score": 0.0, "margin": 0.0}
    top = live[0]
    second = live[1]["score"] if len(live) > 1 else 0.0
    margin = round(top["score"] - second, 3)
    base = {"top": top, "score": top["score"], "margin": margin}
    if cfg["require_anchor"] and not top["anchor"]: return {**base, "link": False, "reason": "no_anchor"}
    if cfg["require_name_agree"] and not top["name_ok"]:
        return {**base, "link": False, "reason": "relationship_name" if top["name_label"] == "rel_mismatch" else "name_not_agreed"}
    if not corroborated(top, cfg):
        return {**base, "link": False, "reason": "indel_needs_ip" if top["indel"] else "confusable_needs_corroboration"}
    if top["score"] < cfg["T_link"]: return {**base, "link": False, "reason": "low_score"}
    if margin < cfg["T_margin"]: return {**base, "link": False, "reason": "low_margin"}
    return {**base, "link": True, "reason": ""}
