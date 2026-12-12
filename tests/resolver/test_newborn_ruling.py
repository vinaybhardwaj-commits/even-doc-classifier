"""Ruling: a link that landed on a baby's own record -> mother when the page is dated inside her delivery admission, baby after discharge,
review when undated. Synthetic registry stub."""
from datetime import date
from types import SimpleNamespace as NS
from classifier.resolver import newborn as NB

V = lambda s, e: {"ip": "IP-1", "start": s, "end": e}
MOM = {"individual_id": "m", "names": ["Sunita Devi Rao"], "age": 30, "visits": [V(date(2026, 7, 8), date(2026, 7, 11))]}
BABY = {"individual_id": "b", "names": ["Baby of Sunita Devi Rao"], "age": 0.03, "visits": [V(date(2026, 7, 9), date(2026, 7, 11))]}
REG = NS(inds={"m": MOM, "b": BABY})
CFG = {"ip_date_slack_days": 1}


def test_ruling_by_page_date():
    NB.mother_of.__defaults__[0].clear()
    assert NB.ruling([date(2026, 7, 9)], BABY, REG, CFG) == ("mother", MOM)
    assert NB.ruling([date(2026, 7, 20)], BABY, REG, CFG)[0] == "baby"
    assert NB.ruling([], BABY, REG, CFG)[0] == "review"


def test_no_identifiable_mother_keeps_the_babys_record():
    NB.mother_of.__defaults__[0].clear()
    assert NB.ruling([date(2026, 7, 9)], BABY, NS(inds={"b": BABY}), CFG) == ("keep", None)


def test_future_or_far_off_page_date_goes_to_review_not_baby():
    NB.mother_of.__defaults__[0].clear()
    assert NB.ruling([date(2031, 1, 1)], BABY, REG, CFG)[0] == "review"          # future
    assert NB.ruling([date(2028, 7, 20)], BABY, REG, CFG)[0] == "review"         # > 1 year after discharge
    assert NB.ruling([date(2026, 7, 20)], BABY, REG, CFG)[0] == "baby"           # ordinary follow-up


def test_mother_link_uses_the_registry_kx_uhid_key():
    from classifier.resolver import restore  # noqa: F401  (module import only)
    import inspect, classifier.resolver.doclevel as DL
    assert 'mom.get("kx_uhid")' in inspect.getsource(DL) and 'mom.get("uhid")' not in inspect.getsource(DL)
