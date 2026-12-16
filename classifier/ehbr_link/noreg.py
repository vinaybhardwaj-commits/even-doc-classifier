"""No-UHID resolver (EHBR). For a document with no readable UHID: score every registry individual that shares a name token with the pages on
name, DOB or age, sex and admission dates (IP number / dates against the Even visits); candidates above THRESHOLD with a clear MARGIN over the
runner-up go to an independent Opus read of the page images (confirm hook: same / different / cannot_tell). Only 'same' on the SAME
candidate links. Everything else stays unlinked and carries its top candidates (record['candidates']) for /review. Vetoes (no score can
outvote them): sex differs, DOB differs, age differs by more than AGE_TOL at the document date, relationship / baby name.
Scores are in [0,1]: name 0.50, DOB-or-age 0.25, sex 0.10, admission 0.15."""
from ..identity import normalize as N
from .blocks import has_block
from ..resolver import names as NM, evidence as E

THRESHOLD, MARGIN, AGE_TOL, MAX_CANDS = 0.80, 0.15, 3, 4
W = {"name": 0.50, "dob_age": 0.25, "sex": 0.10, "adm": 0.15}


def _age_at(ind, d):
    if ind["dob"] and d: return (d - ind["dob"]).days / 365.25
    return ind["age"] if isinstance(ind["age"], (int, float)) else None


def score(ev, ind):
    """-> (score, parts, veto|None). ev = evidence.build(...)"""
    if ev["rel"] or ev["baby"]: return 0.0, {}, "relationship_or_baby_name"
    sims = [NM.similarity(n, rn) for n in ev["names"] or [ev["name"]] for rn in ind["names"] if N.name_tokens(n)]
    sim = max([s for s in sims if s is not None], default=0.0)
    parts = {"name": sim * W["name"]}
    d = (ev["dates"] or [None])[0]
    if ev["sex"] and ind["gender"] and ev["sex"] != ind["gender"]: return 0.0, parts, "sex"
    if ev["dobs"] and ind["cdob"]:
        if ind["cdob"] not in ev["dobs"]: return 0.0, parts, "dob"
        parts["dob_age"] = W["dob_age"]
    elif ev["age"] is not None and _age_at(ind, d) is not None:
        gap = abs(ev["age"] - _age_at(ind, d))
        if gap > AGE_TOL: return 0.0, parts, "age"
        parts["dob_age"] = W["dob_age"] * (1.0 if gap <= 1 else 0.5)
    if ev["sex"] and ind["gender"]: parts["sex"] = W["sex"]
    ipv = [v for v in ind["visits"] if v["type"] == "IP"]
    if (ev["ips"] and any(v["ip"] in ev["ips"] for v in ipv)) or (ev["dates"] and any(v["start"] and all(v["start"] <= x <= (v["end"] or v["start"]) for x in ev["dates"]) for v in ipv)):
        parts["adm"] = W["adm"]
    return round(sum(parts.values()), 4), parts, None


def candidates(ev, reg, hospital_uid=None):
    """Registry individuals sharing a name token with the pages, scored, best first (vetoed ones dropped)."""
    ids = set()
    for n in ev["names"] or [ev["name"]]:
        for t in N.name_tokens(n):
            if len(t) > 1: ids |= reg.name_idx.get(NM.phon(t), set())
    out = []
    for iid in ids:
        ind = reg.inds[iid]
        if hospital_uid and ind["hospital_uid"] and ind["hospital_uid"] != hospital_uid: continue
        s, parts, veto = score(ev, ind)
        if not veto and s > 0: out.append({"individual_id": iid, "uhid": ind["kx_uhid"], "score": s, "parts": parts})
    return sorted(out, key=lambda c: -c["score"])


def cand_dict(ind):
    """Registry individual -> the candidate block the Opus page confirm is shown."""
    return {"uhid": ind["kx_uhid"], "names": ind["names"], "gender": ind["gender"], "gender_raw": ind["gender_raw"], "age_raw": ind["age_raw"],
            "visits": [{"start": str(v["start"]) if v["start"] else "", "end": str(v["end"]) if v["end"] else ""} for v in ind["visits"] if v["type"] == "IP"]}


def resolve_noreg(r, row, reg, cfg, confirm=None, hospital_uid=None):
    """One unlinked document record r (reason in no-UHID set) -> new record. confirm(evidence_summary, [cand], ctx) -> {verdict, candidate, reason}
    (resolver.adjudicate_bedrock.make_page_adjudicator); None = no model: candidates only."""
    if has_block(r): return dict(r, noreg="kept_block")
    ev = E.build(row, cfg["unknown_issuer_is_even"])
    cs = candidates(ev, reg, hospital_uid)[:MAX_CANDS]
    r = dict(r, candidates=[{k: c[k] for k in ("uhid", "score")} for c in cs])
    top = cs[0] if cs else None
    if not top or top["score"] < THRESHOLD or (len(cs) > 1 and top["score"] - cs[1]["score"] < MARGIN):
        r["noreg"] = "below_threshold" if top else "no_candidate"; return r
    ind = reg.inds[top["individual_id"]]
    if confirm is None: r["noreg"] = "needs_confirm"; return r
    cand = cand_dict(ind)
    v = confirm({"document_dates": [str(d) for d in ev["dates"]]}, [cand], {"sha256": r.get("unit_sha256") or r.get("file"), "file": r.get("file")})
    if v.get("verdict") == "same" and v.get("candidate") == ind["kx_uhid"]:
        r.update(status="linked", individual_id=top["individual_id"], patient_uhid=ind["kx_uhid"], rung="NOREG", reasons=[])
        r["flags"] = sorted(set(r.get("flags", [])) | {"noreg_opus_confirmed"}); r["noreg"] = "linked"
    else: r["noreg"] = "opus_" + str(v.get("verdict") or "cannot_tell")
    return r
