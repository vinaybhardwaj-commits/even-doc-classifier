"""Date of birth and mobile number printed on a page, matched against the registry (individuals.dob / mobiles).

strong  the page DOB equals the person's dob, or the page mobile is one of the person's OWN numbers, AND the page name shares a name
        token with the person. A feature that agrees; an anchor only together with the existing gates (name agrees, age, sex).
weak    the page mobile is a relative's number on the person's record (ec_mobile / cg_mobile): a small bonus, never an anchor, never alone.
veto    the page DOB / mobile belongs to ANOTHER registered person (not this one) whose name goes with the page name: another patient's
        identity printed with their name. A shared DOB alone is not a veto (many people share a birth date)."""
from ..identity import normalize as N
from . import names as NM


def page_names(ev):
    return [n for n in (ev.get("names") or ([ev["name"]] if ev.get("name") else [])) if N.name_tokens(n)]


def _tok(ev, ind):
    return any(NM.share_token(n, ind["names"]) for n in page_names(ev))


def _agree(ev, ind):
    return any(N.name_agrees(n, rn) for n in page_names(ev) for rn in ind["names"] if not N.has_relationship(n))


def strong(ev, ind):
    """-> list of 'dob' / 'mobile' that agree strongly (name token shared), possibly empty."""
    if not _tok(ev, ind): return []
    out = []
    if ind.get("cdob") and ind["cdob"] in ev.get("dobs", ()): out.append("dob")
    if ind.get("mobiles") and ind["mobiles"] & set(ev.get("mobiles", ())): out.append("mobile")
    return out


def weak(ev, ind):
    return bool(ind.get("rel_mobiles") and ind["rel_mobiles"] & set(ev.get("mobiles", ()))) and not (ind.get("mobiles") and ind["mobiles"] & set(ev.get("mobiles", ())))


def candidates(ev, reg):
    """individual ids whose strong contact match holds for this evidence (generation only; scoring and gates decide)."""
    out = set()
    for m in ev.get("mobiles", ()): out |= reg.by_mobile.get(m, set())
    for d in ev.get("dobs", ()): out |= reg.by_dob.get(d, set())
    return {i for i in out if strong(ev, reg.inds[i])}


def veto(ev, ind, reg):
    """-> reason | None. The page prints a DOB / mobile that is another registered person's, with a name that goes with that person."""
    if reg is None or not (ev.get("dobs") or ev.get("mobiles")): return None
    iid = ind["individual_id"]
    for m in ev.get("mobiles", ()):
        if m in ind.get("mobiles", ()) or m in ind.get("rel_mobiles", ()): continue
        for o in set(reg.by_mobile.get(m, ())) - {iid}:
            oi = reg.inds[o]
            if m in oi["mobiles"] and _other(ev, oi, ind): return "contact_other_person_mobile"
    for d in ev.get("dobs", ()):
        if ind.get("cdob") == d: continue
        for o in set(reg.by_dob.get(d, ())) - {iid}:
            if _other(ev, reg.inds[o], ind): return "contact_other_person_dob"
    return None


def _other(ev, oi, ind):
    """The page name goes with the other person oi: agrees with them, or shares a token with them and none with the candidate."""
    if oi["uhids"] and set(oi["uhids"]) & set(ind["uhids"]): return False       # same person under another record
    return _agree(ev, oi) or (_tok(ev, oi) and not _tok(ev, ind))
