import pytest
from classifier.resolver import uhid as U, names as NM


@pytest.mark.parametrize("a,b", [("0", "6"), ("0", "8"), ("0", "9"), ("6", "8"), ("8", "9"), ("1", "7"), ("5", "6"), ("3", "8"), ("2", "7")])
def test_confusion_pairs(a, b): assert b in U.CONFUSABLE[a] and a in U.CONFUSABLE[b]


@pytest.mark.parametrize("a,b", [("1", "2"), ("4", "9"), ("3", "5")])
def test_not_confusable(a, b): assert b not in U.CONFUSABLE.get(a, ())


KNOWN = {"UHID-123456", "UHID-123486", "UHID-654321", "AH12345"}


def test_near_miss_substitution():
    assert U.near_misses("UHID-123466", KNOWN) == {"UHID-123456": 1, "UHID-123486": 1}


def test_near_miss_two_ops_and_limit():
    assert U.near_misses("UHID-170856", {"UHID-120356"}) == {"UHID-120356": 2}
    assert U.near_misses("UHID-170896", {"UHID-120356"}) == {}           # 3 ops
    assert "UHID-123456" in U.near_misses("UHID-123466", KNOWN, max_ops=1)
    assert U.near_misses("UHID-923466", KNOWN, max_ops=1) == {}      # 9->1? not confusable
    assert U.near_misses("UHID-123999", KNOWN) == {}                  # too far


def test_near_miss_indel():
    assert U.near_misses("UHID-12346", KNOWN)["UHID-123456"] == 1     # dropped digit
    assert U.near_misses("UHID-1234566", KNOWN)["UHID-123456"] == 1   # extra digit


def test_letters_cost_one_op():
    assert U.near_misses("UHID-1234S6", {"UHID-123456"}) == {"UHID-123456": 1}
    assert U.near_misses("UHID-1234B6", {"UHID-123486"}) == {"UHID-123486": 1}
    assert U.near_misses("UHID-12345I", {"UHID-123451"}) == {"UHID-123451": 1}
    assert U.parse("UHID-12O456") == ("UHID-", "120456", 0)           # O->0 is exact (matches normalize_uhid)


def test_exact_is_not_a_near_miss(): assert U.near_misses("UHID-123456", KNOWN).get("UHID-123456") is None


def test_only_registry_kept(): assert U.near_misses("UHID-123466", {"UHID-999999"}) == {}


def test_short_uhid_never_fuzzy(): assert U.near_misses("UHID-123", {"UHID-128"}) == {}


def test_ah_uhid():
    assert U.near_misses("AH12365", {"AH12385"}) == {"AH12385": 1}
    assert U.near_misses("AH12345", {"AH12385"}) == {}                # 4<->8 not in the table


def test_equivalent():
    assert U.equivalent("UHID-123466", "UHID-123486") and not U.equivalent("UHID-123456", "UHID-999999")
    assert not U.equivalent("UHID-100001", "UHID-100002")             # consecutive numbers are different patients


@pytest.mark.parametrize("a,b", [("Lakshmi", "Laxmi"), ("Sita Devi", "Seetha Devi"), ("Mr. Mohammed Rafi", "Rafi Muhammad"),
    ("Venkatesh Prasad", "Wenkatesha Prasada"), ("Naveen Kumar", "Navin Kumar"), ("Kumar Ramesh", "Ramesh Kumar"),
    ("Manjunath", "Manjunatha"), ("Dr. Anitha Reddy", "Anita Reddi"), ("Veera Bhadra", "Veerabhadra")])
def test_name_agree_transliteration(a, b): assert NM.similarity(a, b) >= 0.85


@pytest.mark.parametrize("a,b", [("Suresh", "Ramesh"), ("Ramesh Kumar", "Ramesh Gowda"), ("Anil", "Anal"), ("Rakesh", "Rajesh"), ("Priya Rao", "Sunil Nair")])
def test_name_not_agree(a, b): assert NM.similarity(a, b) < 0.85


def test_initials_weak_and_single_token_capped():
    assert NM.similarity("R Kumar", "Ramesh Kumar") < 0.9
    assert NM.similarity("Ramesh", "Ramesh Kumar") <= 0.7
    assert NM.similarity("", "Ramesh") is None


def test_baby_helpers():
    assert NM.is_baby("Baby of Priya Rao") and NM.is_baby("B/O Priya Rao") and NM.is_baby("Infant Priya")
    assert not NM.is_baby("Priya Rao") and not NM.is_baby("Sita W/O Ramesh")
    assert NM.baby_parent_name("B/O Priya Rao") == "Priya Rao" and NM.baby_parent_name("Baby of Priya Rao") == "Priya Rao"
