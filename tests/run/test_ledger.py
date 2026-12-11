"""One spend ledger per run: charge/afford, adopt/sync dedupe, Gate allowance. No network."""
import json, os, sys
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from classifier.run import ledger as LG
from classifier.run.config import Ctx


def mkc(tmp, usd=1.0): return Ctx(out=str(tmp / "o"), hospital="EHRC", max_usd=usd, log=lambda *a: None)


def test_charge_afford_remaining_by_stage_and_torn_line(tmp_path):
    c = mkc(tmp_path); led = LG.for_ctx(c)
    led.charge("a", 0.3); led.charge("a", 0.2, estimate=True); led.charge("b", 0.1); led.charge("z", 0)
    open(led.path, "a").write('{"stage": "torn", "us')
    assert led.by_stage() == {"a": 0.5, "b": 0.1} and abs(led.remaining() - 0.4) < 1e-9
    assert led.afford(0.1, 10) == 4 and led.afford(0.1, 2) == 2 and led.afford(0, 7) == 7


def test_sync_adopts_summary_once_and_does_not_double_count_read_ledger(tmp_path):
    c = mkc(tmp_path); os.makedirs(os.path.dirname(c.read_summary))
    json.dump({"cost_usd": 0.4}, open(c.read_summary, "w"))
    led = LG.sync(c); LG.sync(c); assert led.by_stage() == {"read": 0.4}          # summary-only spend added once
    led.charge("read", 0.1)                                                       # read_stage charging itself on top
    open(c.read_out, "w").write(json.dumps({"kind": "read", "cost_usd": 0.5}) + "\n")
    assert LG.sync(c).by_stage() == {"read": 0.5}                                 # reads.jsonl total 0.5: adopt only the missing 0.0
    os.makedirs(c.p("resolve", "state")); json.dump({"usd": 0.2}, open(c.p("resolve", "state", "cost.json"), "w"))
    assert LG.sync(c).by_stage() == {"read": 0.5, "resolve": 0.2}


def test_gate_allows_only_what_ledger_affords(tmp_path):
    led = LG.for_ctx(mkc(tmp_path, 0.0105)); g = LG.Gate(led, "classify.titles")
    for _ in range(5): g.take(0.002)
    with pytest.raises(LG.Gate.Capped): g.take(0.002)
    assert g.capped and g.calls == 5 and abs(g.charge() - 0.01) < 1e-9
    assert led.by_stage() == {"classify.titles": 0.01} and json.loads(open(led.path).readline())["estimate"] is True


def test_identity_spent_usd_reads_the_ledger_not_the_resolver(tmp_path):
    from classifier.run import identity_stage
    c = mkc(tmp_path); led = LG.for_ctx(c); led.charge("classify.panel", 0.3); led.charge("identity", 0.1); led.charge("resolve", 0.5)
    assert identity_stage.spent_usd(c) == pytest.approx(0.4)
