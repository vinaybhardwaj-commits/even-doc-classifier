import os, sys, json, collections
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "classifier", "student"))
import numpy as np
from common import split_files, class_maps, titled, MIN_TRAIN
import calibrate

def _files(n=300):
    shas = [f"s{i:04d}" for i in range(n)]; strat = {s: f"F{i % 7}" for i, s in enumerate(shas)}; return shas, strat

def test_split_no_file_in_two_splits_and_blind_only_in_test():
    shas, strat = _files(); blind = set(shas[:12])
    sp = split_files(shas, strat, blind)
    assert set(sp) == set(shas) and all(v in ("train", "val", "test", "test_blind") for v in sp.values())
    assert {s for s, v in sp.items() if v == "test_blind"} == blind          # blind files only in the blind split, and all of them
    assert not any(sp[s] != "test_blind" for s in blind)
    c = collections.Counter(sp.values()); assert c["train"] > c["val"] and c["train"] > c["test"]

def test_split_page_level_never_leaks():
    shas, strat = _files(120); sp = split_files(shas, strat, set())
    pages = [(s, p) for s in shas for p in range(3)]
    per = collections.defaultdict(set)
    for s, p in pages: per[s].add(sp[s])
    assert all(len(v) == 1 for v in per.values())

def test_split_deterministic_and_stratified():
    shas, strat = _files(); a = split_files(shas, strat, set()); assert a == split_files(shas, strat, set())
    for f in set(strat.values()):
        assert any(a[s] == "val" for s in shas if strat[s] == f) and any(a[s] == "test" for s in shas if strat[s] == f)

def test_label_mapping_rare_to_family():
    rows = [dict(form_code="A")] * MIN_TRAIN + [dict(form_code="B")] * (MIN_TRAIN - 1)
    f2c, classes = class_maps(rows, {"A": "FAM1", "B": "FAM2", "C": "FAM3"})
    assert f2c["A"] == "A" and f2c["B"] == "RARE_FAM2" and f2c["C"] == "RARE_FAM3"
    assert classes == sorted({"A", "RARE_FAM2", "RARE_FAM3"})

def test_titled():
    assert titled("title_rule") and titled("title_rule_v1.3.1") and not titled("panel_cheap") and not titled("opus_vote")

def test_threshold_for_and_temperature():
    conf = np.array([0.99] * 50 + [0.6] * 50); ok = np.array([1] * 50 + [0, 1] * 25, dtype=float)
    assert calibrate.threshold_for(conf, ok, 0.97) == 0.99
    assert calibrate.threshold_for(conf, ok, 0.97, min_n=60) is None
    rng = np.random.default_rng(0); y = rng.integers(0, 5, 2000); z = rng.normal(size=(2000, 5)); z[np.arange(2000), y] += 2; z *= 4   # overconfident
    assert calibrate.fit_temperature(z, y) > 1.5

def test_content_groups_keep_duplicate_files_together():
    from common import content_groups, split_files_grouped
    fh = {"a": {"h1", "h2"}, "b": {"h2", "h3"}, "c": {"h4"}, "d": {"h3"}, "e": {"h5"}}
    g = content_groups(fh); assert g["a"] == g["b"] == g["d"] and g["c"] != g["a"] and g["e"] != g["c"]
    shas = list(fh) + [f"x{i}" for i in range(60)]; fh.update({f"x{i}": {f"u{i}"} for i in range(60)})
    g = content_groups(fh); strat = {s: "F" for s in shas}
    sp = split_files_grouped(shas, strat, {"a"}, g)
    assert sp["a"] == sp["b"] == sp["d"] == "test_blind"                  # a group touching a blind file is blind
    assert all(sp[s] != "test_blind" for s in shas if g[s] != g["a"])

def test_family_threshold_uses_lower_bound():
    import policy
    rng = np.random.default_rng(1); conf = np.sort(rng.uniform(0.99, 1, 400))[::-1]
    ok = np.ones(400); assert policy.family_threshold(conf, ok, 0.99, 200) is not None
    ok[:5] = 0                                    # 5 errors in the top ranks: point estimate 98.7% at n=400 -> no threshold reaches LB 0.99
    assert policy.family_threshold(conf, ok, 0.99, 200) is None
    assert policy.family_threshold(conf[:100], np.ones(100), 0.99, 200) is None   # too few decisions: unset, not a point estimate
