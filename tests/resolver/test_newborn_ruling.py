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
