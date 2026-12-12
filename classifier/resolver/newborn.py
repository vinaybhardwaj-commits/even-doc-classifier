"""Clinical ruling (binding, both hospitals): during a DELIVERY admission the newborn's pages belong in the MOTHER's chart; a baby gets
its own chart only for care after that. A page whose patient is 'Baby of / B/O / Baby / newborn of <name>' therefore does NOT block
linking to a candidate mother when
  (a) <name> agrees with the candidate's registry name (>= 2 tokens on both sides), and
  (b) the page is dated within the mother's admission: a KX admission of hers (admission..discharge, +-ip_date_slack_days) when she has
      one, else (Altius pre-KX) the file's own admission dates (range of the dates on the file's non-baby pages); or, when the page has
      no date, the baby's age on the page is <= 28 days.
A baby page outside that window (e.g. a 7-month-old) is untouched: it still blocks as a different patient.
`view(ev, ind, cfg)` returns the evidence as seen for that candidate: the passing newborn pages no longer make the file a 'baby' file,
their age/sex are not the patient's, and their 'Baby of X' name counts as the mother's name (X)."""
import re
from datetime import date, timedelta
from ..identity import normalize as N
from . import names as NM

MAX_DAYS = 28.5
FAR_DAYS = 366      # a page dated more than a year from the delivery admission goes to review, never to the baby


_AGE_UNIT = re.compile(r"(\d+(?:\.\d+)?)\s*(d|days?|w|wks?|weeks?|m|mos?|mths?|months?|y|yrs?|years?)(?![a-z])", re.I)
_UNIT_DAYS = {"d": 1, "w": 7, "m": 30.4, "y": 365.25}


def age_days(raw):
    """Age on the page in days, or None when none is written. Reads shorthand the shared parser does not ('3d/M', '7m/Male'); a bare
    'm' is months (a month is already > 28 days, so reading 'M' = male here can only make the test stricter)."""
    a = N.parse_age_sex(raw)[0]
    if a is not None: return round(a * 365, 6)        # parse_age_sex turns days into years by /365
    m = _AGE_UNIT.search(str(raw or ""))
    return float(m.group(1)) * _UNIT_DAYS[m.group(2)[0].lower()] if m else None


def is_baby_record(ind): return any(NM.is_baby(n) for n in ind["names"])


def _is_child(ev, ind):
    """The candidate is itself a child (a baby's own chart is not a mother's chart): age at the earliest document date, else the fixed age, < 14."""
    from datetime import date
    if ind.get("dob"): age = ((min(ev["dates"]) if ev["dates"] else date.today()) - ind["dob"]).days / 365.25
    else: age = ind.get("age")
    return age is not None and age < 14


def _parent_ok(name, ind):
    parent = NM.baby_parent_name(name) or ""
    if len([t for t in N.name_tokens(parent) if len(t) > 1]) < 2: return False
    return any(len(N.name_tokens(rn)) >= 2 and N.name_agrees(parent, rn) for rn in ind["names"])


def _window_ok(page, other_dates, ind, cfg):
    d = N.parse_date(page.get("document_date"))
    age = age_days(page.get("age_sex"))
    if age is not None and age > MAX_DAYS: return False                  # a newborn is <= 28 days old, dated page or not
    if d is None:
        return age is not None
    slack = timedelta(days=cfg.get("ip_date_slack_days", 1))
    ip_visits = [v for v in ind["visits"] if v["ip"] and v["start"]]
    if ip_visits: return any(v["start"] - slack <= d <= (v["end"] or v["start"]) + slack for v in ip_visits)
    return bool(other_dates) and min(other_dates) - slack <= d <= max(other_dates) + slack


def pages(ev, ind, cfg):
    """-> set of 0-based page indexes (into ev['pages']) that are newborn pages of THIS candidate mother; the pseudo index -1 is the
    row-level identity when it is such a page. Empty when the rule is off."""
    if not cfg.get("newborn_in_mother_chart") or is_baby_record(ind) or _is_child(ev, ind): return set()
    pg = ev["pages"]
    others = [d for p in pg if not NM.is_baby(p.get("patient_name")) for d in [N.parse_date(p.get("document_date"))] if d]
    out = set()
    for i, p in enumerate(pg):
        if ev["page_issuer"].get(i) == "other_institution": continue
        if NM.is_baby(p.get("patient_name")) and _parent_ok(p.get("patient_name"), ind) and _window_ok(p, others, ind, cfg): out.add(i)
    r = ev.get("row_ident") or {}
    if NM.is_baby(r.get("patient_name")) and _parent_ok(r.get("patient_name"), ind) and _window_ok(r, others, ind, cfg): out.add(-1)
    return out


def view(ev, ind, cfg):
    """ev unchanged (same object) unless this mother has newborn pages."""
    nb = pages(ev, ind, cfg)
    if not nb: return ev
    pg = ev["pages"]
    keep = [p for i, p in enumerate(pg) if i not in nb]
    r = ev.get("row_ident") or {}
    srcs = ([r] if -1 not in nb else []) + keep
    age = sex = None
    for p in srcs:
        a, s = N.parse_age_sex(p.get("age_sex"))
        age = a if age is None else age; sex = sex or s
    baby_names = [p.get("patient_name") for i, p in enumerate(pg) if i in nb] + ([r.get("patient_name")] if -1 in nb else [])
    parents = [NM.baby_parent_name(n) for n in baby_names if NM.baby_parent_name(n)]
    names = [n for n in ev["names"] if n not in baby_names] + parents
    name = ev["name"] if ev["name"] not in baby_names else (parents[0] if parents else "")
    still_baby = any(NM.is_baby(p.get("patient_name")) for p in keep) or (-1 not in nb and NM.is_baby(r.get("patient_name")))
    return {**ev, "age": age, "sex": sex, "names": names, "name": name, "baby": still_baby, "newborn_pages": sorted(nb)}


# ---- a link that landed on the BABY's own registry record: apply the ruling by the page date ----
def mother_of(baby, reg, cache={}):
    """The registered mother of a baby record named 'Baby of <name>': a non-baby, non-child adult whose registry name agrees with <name>
    (>= 2 tokens each side) and who has an admission overlapping the baby's first admission. -> (individual, her delivery visit) | None.
    Several such mothers -> None (not decidable)."""
    key = baby["individual_id"]
    if key in cache: return cache[key]
    parent = next((NM.baby_parent_name(n) for n in baby["names"] if NM.is_baby(n) and NM.baby_parent_name(n)), "")
    bv = [v for v in baby["visits"] if v["start"]]
    found = []
    if len([t for t in N.name_tokens(parent) if len(t) > 1]) >= 2 and bv:
        b0 = min(bv, key=lambda v: v["start"]); b1 = b0["end"] or b0["start"]
        for ind in reg.inds.values():
            if ind is baby or is_baby_record(ind) or (ind.get("age") is not None and ind["age"] < 14): continue
            if not any(len(N.name_tokens(rn)) >= 2 and N.name_agrees(parent, rn) for rn in ind["names"]): continue
            for v in ind["visits"]:
                if v["start"] and v["start"] <= b1 and (v["end"] or v["start"]) >= b0["start"]: found.append((ind, v)); break
    cache[key] = found[0] if len(found) == 1 else None
    return cache[key]


def ruling(dates, baby, reg, cfg):
    """-> (verdict, mother individual | None): 'mother' (page dated inside the mother's delivery admission), 'baby' (dated after her discharge),
    'review' (no date, or a date before the admission), 'keep' (no identifiable mother: the baby's own record stands)."""
    m = mother_of(baby, reg)
    if not m: return "keep", None
    mom, v = m
    if not dates: return "review", mom
    slack = timedelta(days=cfg.get("ip_date_slack_days", 1)); end = v["end"] or v["start"]
    if any(d > date.today() or d < v["start"] - timedelta(days=FAR_DAYS) or d > end + timedelta(days=FAR_DAYS) for d in dates):
        return "review", mom                      # a future / impossible or far-off date is a misread, not care after the admission
    if all(v["start"] - slack <= d <= end + slack for d in dates): return "mother", mom
    if all(d > end + slack for d in dates): return "baby", mom
    return "review", mom
