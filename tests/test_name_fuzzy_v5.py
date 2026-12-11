from classifier.identity import normalize as N
from classifier.resolver import config as C


def test_v5_rule_accepts_one_edit_per_token_and_two_hits():
    assert N.name_agrees_v5("Mr. Nagaraj K Kumar", "Mr Nagaraju K Kumar")      # Nagaraj~Nagaraju, Kumar exact
    assert N.name_agrees_v5("CHANDRIMA BARDHAN", "Chandrima Bardhan")
    assert N.name_agrees_v5("Ravi", "Ravi Shankar")                            # single-token side needs 1 hit


def test_v5_rule_rejects_short_edits_one_hit_and_relationships():
    assert not N.name_agrees_v5("Ali Khan", "Ala Khan")                        # tokens under 4 letters need an exact match
    assert not N.name_agrees_v5("Priya Sharma", "Priya Nair")                  # 1 hit of 2 needed
    assert not N.name_agrees_v5("Baby of Priya Sharma", "Priya Sharma")
    assert not N.name_agrees_v5("", "Priya Sharma")


def test_profile_flag_only_in_batch():
    assert C.load_profile("batch").get("name_fuzzy_v5") is True
    assert not C.load_profile("reviewed").get("name_fuzzy_v5")


def test_family_v5_flag_only_in_batch():
    assert C.load_profile("batch").get("family_v5") is True
    assert not C.load_profile("reviewed").get("family_v5")
