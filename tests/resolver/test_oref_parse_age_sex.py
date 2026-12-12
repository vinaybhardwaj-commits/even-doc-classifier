"""Oref repro: parse_age_sex reads the months field of 'NN Y, N M, N D/Female' as sex M, and 'N D' as N years."""

from classifier.identity.normalize import parse_age_sex


def test_months_m_is_not_male():
    assert parse_age_sex("40 Y ,4 M,16 D/Female")[1] == "F"


def test_days_unit():
    assert parse_age_sex("9 D/Male")[0] < 1


def test_units_add_and_lone_m_is_male():
    a, s = parse_age_sex("40 Y ,4 M,16 D/Female")
    assert abs(a - (40 + 4 / 12 + 16 / 365)) < 1e-6 and s == "F"
    assert parse_age_sex("45 M") == (45.0, "M")
    assert parse_age_sex("3 months F") == (0.25, "F")
