"""Fix round: id-format-independent exclusion (B1) + single guarded writer incl. Modal assembly (B2). Synthetic ids only."""
import json, os, re, sys, tempfile
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "medgemma"))
from cycle import exclusion as XL, harvest, build_cls_set, harvest_reader
try:
    from test_cycle_hygiene import fake_rcr, SHA, pid, wj
except ImportError:
    from .test_cycle_hygiene import fake_rcr, SHA, pid, wj
V = ["CONSENT_HOSPITALIZATION", "DISCHARGE_SUMMARY", "BLANK_OR_STRUCK_THROUGH", "UNSURE", "ADMISSION_SLIP"]
K = lambda n: ("%02x" % (n + 0xa0)) * 32      # clean file sha with a prefix unlike the zero-padded blind ones
def ex1(): return XL.build(fake_rcr([pid(1)], [pid(2)]), write=False)
def batch_row(n, p=0, **k): s = SHA(n) if n < 5 else K(n); return dict(id=f"{s[:16]}_{p}", sha256=s, page=p, form_code="DISCHARGE_SUMMARY", decided_by="title_rule", **k)
@pytest.mark.parametrize("i", [f"{SHA(1)[:16]}_0", f"{SHA(1)[:16]}_3", f"{SHA(1)}_0001", f"{SHA(1)}_1", SHA(1), SHA(1)[:16], f"{SHA(1)}_p2_plain", f"{SHA(1)}_4#x", f"{SHA(1)}_0000".upper(), f"{SHA(1)[:12]}_9"])
def test_every_id_format_of_a_blind_file_is_a_hit(i): assert ex1().hit(i)
def test_clean_and_synthetic_ids_pass_unparseable_fail_closed():
    e = ex1()
    for i in (f"{K(9)[:16]}_0", f"{K(9)}_0003", "syn123", "moz4_plain", "mozc7_2"): assert not e.hit(i), i
    for i in ("", "page-7", "xyz_1"): assert e.hit(i), i                       # cannot prove clean -> excluded
    assert e.hit(dict(id="opaque", sha256=SHA(2))) and e.hit(dict(id="opaque", file=SHA(1))) and not e.hit(dict(id="syn1", file="synth"))
def test_assert_clean_catches_batch_runner_ids():
    e = ex1()
    with pytest.raises(XL.LeakError): XL.assert_clean([batch_row(1), batch_row(9)], e)
    with pytest.raises(XL.LeakError): XL.assert_clean(["not-a-page-id"], e)
def test_reviewer_bypass_harvest_now_fails_closed():
    R = fake_rcr([pid(1)], [pid(2)]); rows = [batch_row(1, 0), batch_row(2, 3), batch_row(1, 7), batch_row(5, 0), batch_row(6, 1)]
    wj(R + "/pages.jsonl", rows); got, S = harvest.harvest([R + "/pages.jsonl"], rcr=R, vocab=V)
    assert sorted(got) == sorted([rows[3]["id"], rows[4]["id"]]) and S["rejected"]["excluded_file_or_blind"] == 3
    with pytest.raises(XL.LeakError): build_cls_set.build([dict(r, trust="title_rule") for r in rows[:3]], vocab=V, rcr=R)
def test_reader_harvest_batch_ids():
    R = fake_rcr([pid(1)]); wj(R + "/r.jsonl", [dict(id=f"{SHA(1)[:16]}_2", engine="opus", text="x"), dict(id=f"{K(4)[:16]}_2", engine="opus", text="x")])
    rows, S = harvest_reader.harvest_reader([R + "/r.jsonl"], rcr=R); assert list(rows) == [f"{K(4)[:16]}_2"]
def test_write_jsonl_refuses_leaks_and_writes_nothing():
    e = ex1(); d = tempfile.mkdtemp(); p = d + "/train.jsonl"
    with pytest.raises(XL.LeakError): XL.write_jsonl(p, [dict(id=f"{K(9)}_0001"), dict(id=f"{SHA(2)[:16]}_1")], e)
    assert not os.path.exists(p) and not os.path.exists(p + ".tmp")
    assert XL.write_jsonl(p, [dict(id=f"{K(9)}_0001")], e) == 1 and os.path.exists(p)
def _synth():
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "medgemma", "mrd_synth.py")).read(); return src
def test_modal_assembly_is_guarded_statically():
    s = _synth()
    assert not re.search(r'\.jsonl["\']?\s*,\s*"w"|/train\.jsonl", "w"|/\{name\}\.jsonl", "w"', s)          # no direct train/val writer left
    for fn in re.findall(r"def (assemble\w*)\(", s):
        body = s[s.index(f"def {fn}("):]; body = body[:body.index("@app.local_entrypoint")]
        assert re.search(rf"def {fn}\((codes_csv: str, )?excl: dict", s) and "_finalize(o," in body, fn
def test_modal_finalize_blocks_leaking_replay_row():
    import types
    fake = types.ModuleType("modal")
    class _App:
        def __init__(s, *a, **k): pass
        def function(s, *a, **k): return lambda f: f
        def local_entrypoint(s, *a, **k): return lambda f: f
    class _Img:
        def __getattr__(s, n): return lambda *a, **k: s
    fake.App = _App; fake.Volume = types.SimpleNamespace(from_name=lambda n: None); fake.Image = types.SimpleNamespace(debian_slim=lambda **k: _Img())
    sys.modules["modal"] = fake
    try:
        sys.modules.pop("mrd_synth", None); import mrd_synth
        e = ex1(); o = tempfile.mkdtemp(); sel = [dict(id=f"{K(9)}_0001", file=K(9), source="ehrc")]
        leak = dict(id=f"{SHA(1)[:16]}_5#x", image="a.jpg", file=SHA(1), source="v3x")          # replay row from a blind file, short-id format
        with pytest.raises(XL.LeakError): mrd_synth._finalize(o, sel + [leak], [], e.to_json())
        with pytest.raises(XL.LeakError): mrd_synth._finalize(o, sel, [leak], e.to_json())
        assert not os.path.exists(o + "/train.jsonl") and not os.path.exists(o + "/val.jsonl")
        mrd_synth._finalize(o, sel + [dict(id="syn3", file="synth")], [], e.to_json()); assert os.path.exists(o + "/train.jsonl")
    finally: sys.modules.pop("modal", None); sys.modules.pop("mrd_synth", None)
def test_every_repo_training_writer_uses_the_guard():
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "medgemma")
    for fn in ("build_r5.py", "build_r6.py", "build_r7.py", "build_train.py", "cycle/build_cls_set.py", "cycle/harvest.py", "cycle/harvest_reader.py"):
        t = open(f"{root}/{fn}").read(); assert "write_jsonl(" in t, fn
        assert not re.search(r'(train|val|labels|\{name\}|\{n\})\.jsonl"\s*,\s*"w"', t), fn

def test_image_field_pointing_at_a_blind_page_is_a_hit():
    """adjudicator gap: clean id, but the image path is a blind page / blind file crop"""
    e = ex1(); clean = f"{K(9)}_0003"
    assert not e.hit(dict(id=clean, image=f"../../r6/imgs/{K(9)}_0003.jpg"))
    for img in (f"../../r6/imgs/{SHA(1)}_0004.jpg", f"r8/masked/{SHA(1)}_0004.jpg", f"{SHA(1)[:16]}_4.jpg", f"/data/x/{SHA(2)}/crop.png", f"..\\\\imgs\\\\{SHA(1)}_0001.jpg"):
        assert e.hit(dict(id=clean, image=img)), img
    assert e.hit(dict(id=clean, images=[f"a/{K(9)}_0001.jpg", f"a/{SHA(1)}_0002.jpg"]))
    with pytest.raises(XL.LeakError): XL.assert_clean([dict(id=clean, image=f"../../r6/imgs/{SHA(1)}_0004.jpg")], e)
    with pytest.raises(XL.LeakError): XL.write_jsonl(tempfile.mkdtemp() + "/o.jsonl", [dict(id=clean, image=f"x/{SHA(2)}_0000.jpg")], e)
    assert not e.hit(dict(id="syn1", image="r6/imgs/syn001087.jpg"))

import shutil
def _drop(R, which):
    p = {"ehrc": "medgemma/r4/blind_keys_r5.json", "v2": "medgemma/exclusion/ehbr_blind_v2_pages.txt"}
    if which == "v2": os.remove(f"{R}/{p['v2']}"); return
    k = json.load(open(f"{R}/{p['ehrc']}"))
    if which == "ehrc_empty": k["ehrc_key2"] = []
    if which == "ehbr_empty": k["ehbr_key"] = []
    if which == "blind_missing": os.remove(f"{R}/{p['ehrc']}"); return
    json.dump(k, open(f"{R}/{p['ehrc']}", "w"))
@pytest.mark.parametrize("which", ["ehrc_empty", "ehbr_empty", "blind_missing", "v2", "v2_empty"])
def test_missing_or_empty_required_source_raises(which):
    R = fake_rcr()
    if which == "v2_empty": open(f"{R}/medgemma/exclusion/ehbr_blind_v2_pages.txt", "w").write("\n")
    else: _drop(R, which)
    with pytest.raises(XL.LeakError): XL.build(R)
    with pytest.raises(XL.LeakError): XL.load(R)
def test_an_id_from_each_required_key_file_is_caught():
    R = fake_rcr([pid(11)], [pid(12)]); open(f"{R}/medgemma/exclusion/ehbr_blind_v2_pages.txt", "w").write(pid(13) + "\n"); ex = XL.load(R)
    for n in (11, 12, 13): assert ex.hit(pid(n)) and ex.hit(pid(n, 5))
    assert not ex.hit(pid(14)) and set(ex.meta["by_source"]) >= set(XL.REQUIRED) and not ex.meta["absent_sources"][:0]
