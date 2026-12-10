import json, os, sys
import numpy as np
import fitz
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "classifier"))
import blank, blank_job


def pdf(draw=None):
    d = fitz.open(); p = d.new_page(width=595, height=842)
    if draw: draw(p)
    return d.tobytes()


def filled(p):
    for i in range(45):
        p.insert_text((40, 110 + i * 16), ("ENTRY %d DOSE 5 MG GIVEN BY NURSE SIGNED " % i) * 2, fontsize=11)


def faint(p):  # printed title + a few lines only
    p.insert_text((200, 40), "TITLE OF FORM", fontsize=14)
    p.insert_text((50, 400), "date", fontsize=9); p.insert_text((50, 440), "dose", fontsize=9)


class Fake:
    def __init__(self, text='{"blank": true, "struck_through": true}'): self.calls = []; self.text = text
    def converse(self, **kw):
        self.calls.append(kw)
        return {"output": {"message": {"content": [{"text": self.text}]}}, "usage": {"cacheReadInputTokens": 9}}


def test_pixel_verdicts():
    assert blank.pixel_test(np.full((842, 595), 255, np.uint8))[0] == "blank"
    assert blank.pixel_test(blank.render_gray(pdf(filled)))[0] == "filled"
    assert blank.pixel_test(blank.render_gray(pdf(faint)))[0] in ("blank", "unsure")


def test_printed_grid_lines_are_ignored():
    def grid(p):
        for y in range(100, 800, 20): p.draw_line((30, y), (565, y))
        for x in range(30, 566, 60): p.draw_line((x, 100), (x, 800))
    assert blank.pixel_test(blank.render_gray(pdf(grid)))[0] == "blank"


def test_model_request_shape_and_parse():
    f = Fake()
    r = blank.model_check(b"jpg", f)
    kw = f.calls[0]
    assert kw["modelId"] == "global.anthropic.claude-sonnet-5-5"
    assert kw["system"][1] == {"cachePoint": {"type": "default"}}
    assert "text" in kw["system"][0] and len(kw["system"]) == 2
    assert r["blank"] is True and r["struck_through"] is True
    assert blank.parse_answer('```json\n{"blank": false, "struck_through": false}\n```') == (False, False)


def test_classify_page_routes_unsure_to_model():
    f = Fake('{"blank": false, "struck_through": false}')
    out = blank.classify_page(pdf(filled), client=f)
    assert out["source"] == "pixel" and out["blank"] is False and not f.calls
    out = blank.classify_page(pdf(), client=f)
    assert out["source"] == "pixel" and out["blank"] is True and not f.calls
    out = blank.classify_page(pdf(faint), client=f, use_model=False)
    assert out["source"] in ("pixel", "unsure")


def unsure(p):
    for i in range(14): p.insert_text((50, 130 + i * 40), "dose given by nurse " * 3, fontsize=11)


def test_unsure_goes_to_model():
    f = Fake('{"blank": false, "struck_through": true}')
    out = blank.classify_page(pdf(unsure), client=f)
    assert out["pixel"] == "unsure" and out["source"] == "model" and len(f.calls) == 1
    assert out["blank"] is False and out["struck_through"] is True


def test_model_failure_is_reported_not_raised():
    class Boom:
        def converse(self, **kw): raise RuntimeError("x")
    out = blank.classify_page(pdf(unsure), client=Boom())
    assert out["source"] == "error" and out["blank"] is None


def test_blank_job_local_fake(tmp_path):
    docs = {"a" * 64: pdf(filled), "b" * 64: pdf()}
    calls = []
    def fetch(sha): calls.append(sha); return docs[sha]
    items = [{"sha256": "a" * 64, "page": 1}, {"sha256": "b" * 64, "page": 1}, {"sha256": "c" * 64, "page": 1}]
    out = tmp_path / "o.jsonl"
    assert blank_job.run(items, str(out), fetch=fetch, client=Fake()) == 3
    rows = [json.loads(l) for l in open(out)]
    assert [r["blank"] for r in rows[:2]] == [False, True]
    assert rows[2]["source"] == "error"          # missing object recorded, batch continues
    calls.clear()
    assert blank_job.run(items, str(out), fetch=fetch, client=Fake()) == 1   # resume: only the error row retried
    assert calls == ["c" * 64]


def test_no_temperature_param():
    f = Fake(); blank.model_check(b"jpg", f)
    assert "temperature" not in f.calls[0]["inferenceConfig"]


def test_page_below_one_rejected():
    import pytest
    for bad in (0, -1):
        with pytest.raises(ValueError):
            blank.render_gray(pdf(filled), bad)
        with pytest.raises(ValueError):
            blank.render_jpeg(pdf(filled), bad)


def struck(p):
    filled(p); p.draw_line((60, 130), (540, 790), width=2.5)


def test_heavy_strike_through_routes_to_model():
    f = Fake('{"blank": true, "struck_through": true}')
    assert blank.classify_page(pdf(filled), client=f)["source"] == "pixel"   # no stroke: filled, no call
    assert not f.calls
    out = blank.classify_page(pdf(struck), client=f)
    assert out["pixel"] == "unsure" and out["source"] == "model" and len(f.calls) == 1
    assert out["blank"] is True


def test_load_last_wins(tmp_path):
    p = tmp_path / "o.jsonl"
    p.write_text(json.dumps({"sha256": "x", "page": 1, "source": "error"}) + "\n"
                 + json.dumps({"sha256": "x", "page": 1, "source": "model", "blank": True}) + "\n")
    assert blank_job.load_last(str(p))[("x", 1)]["source"] == "model"
