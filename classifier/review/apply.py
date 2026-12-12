"""Apply human decisions to one resolver record (shared by the ladder and the Path A+B combine)."""


def apply_human(rec, key, overrides, reg, adm=None, vetoed=None):
    """rec: resolver record (mutated and returned). adm: {admission_ip, admission_match_by, flags} the ladder computed for the chosen
    patient, if any. A human link beats the model; a human outside beats the model; a rejected patient is never linked."""
    if not (overrides and key): return rec
    lk, out, bad = overrides.link(key), overrides.outside(key), overrides.rejected(key)
    if not lk and rec.get("status") == "linked" and rec.get("individual_id") in bad:       # link to a rejected patient: dropped
        vetoed = rec["individual_id"]
        rec.update(status="unresolved", patient_uhid=None, individual_id=None, admission_ip=None, admission_match_by="none", rung="R6", reasons=["human:not_this_patient"])
    if vetoed and "human:not_this_patient" not in rec["reasons"]: rec["reasons"] = list(rec["reasons"]) + ["human:not_this_patient"]
    if lk and lk["individual_id"] in reg.inds:
        ind, adm = reg.inds[lk["individual_id"]], adm or {"admission_ip": None, "admission_match_by": "none", "flags": []}
        ip = lk.get("admission_ip") or adm["admission_ip"]
        rec.update(patient_uhid=ind["kx_uhid"], individual_id=ind["individual_id"], admission_ip=ip,
                   admission_match_by="human_review" if lk.get("admission_ip") else adm["admission_match_by"], status="linked", rung="HUMAN",
                   link_method="human_review", score=None, margin=None, reasons=[], decision_id=lk["decision_id"], decided_by=lk["user"],
                   evidence=[f"human_review by {lk['user']} at {lk['ts']}"], flags=sorted(set(rec.get("flags", [])) | {"human_review"} | set(adm["flags"])))
    elif lk:
        rec["flags"] = sorted(set(rec.get("flags", [])) | {"human_link_unknown_individual"})
    elif out:
        rec.update(status="unresolved", rung="HUMAN", link_method="human_review", patient_uhid=None, individual_id=None, admission_ip=None,
                   admission_match_by="none", reasons=["human:outside_record"], decision_id=out["decision_id"], decided_by=out["user"],
                   evidence=[f"human_review by {out['user']} at {out['ts']}: outside / other hospital"], flags=sorted(set(rec.get("flags", [])) | {"human_review", "human_outside"}))
    return rec
