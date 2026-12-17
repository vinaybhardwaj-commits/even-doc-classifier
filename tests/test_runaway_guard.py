import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "medgemma"))
import loopguard as g
def test_ok(): assert g.runaway("a normal page\nwith a few lines\nof text " * 1, "stop") is None
def test_cap(): assert g.runaway("x", "length") == "length_cap"
def test_too_long(): assert g.runaway("word " * 1500, "stop", expected_chars=1000) == "too_long"
def test_expected_ok(): assert g.runaway("line %d here\n" * 0 + "".join(f"item number {i} done\n" for i in range(60)), "stop", expected_chars=1500) is None
def test_repeat_lines(): assert g.runaway("header\n" + "BP 120/80 mmHg\n" * 5 + "end", "stop") == "repeat_lines"
def test_uniq_ratio(): assert g.repeats_lines("\n".join(["alpha beta", "gamma delta"] * 10))
def test_stop_tokens(): assert g.stop_tokens(1500) > 2500
