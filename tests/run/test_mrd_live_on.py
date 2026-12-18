"""mrd-live-on: MedGemma is the production default. Default routing = routing/mrd-live.yaml, one-env rollback (ROUTING_CONFIG=legacy), no Sonnet, secrets never logged / summarised,
the Opus-unavailable safe path (no Bedrock access yet), and both MedGemma stages send the training render (JPEG q85, long side <= 1600)."""
import io, json, os, sys
import pytest, yaml
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from PIL import Image
from classifier.run import batch as B, routing as RT, classify, c10 as K, mreader as M, read_stage, render, opus_check, file_stage
from classifier.run.config import read_jsonl
from . import test_batch as TB, test_c10_cascade as TCC, test_mreader as TM
import classifier.pipeline.common as C

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
CANARY_ID, CANARY_SECRET = "ak-CANARYID123456", "as-CANARYSECRET654321"


def run_with(tmp_path, env=None, hooks_extra=None, extra=()):
    inbox, mirror = TB.world(tmp_path); calls = TB.Calls(); hooks = TB.hooks_for(calls); hooks.update(hooks_extra or {}); log = []; seen = []
    orig = hooks["stage_fns"]["classify"]; hooks["stage_fns"]["classify"] = lambda ctx: (seen.append(ctx), orig(ctx))[1]
    a = TB.args(tmp_path, extra); rc, summary = B.run_batch(a, inbox, mirror, hooks=hooks, sleep=lambda s: None, log=log.append)
    return rc, summary, log, seen, mirror


def test_default_routing_is_mrd_live(tmp_path, monkeypatch):
    monkeypatch.delenv("ROUTING_CONFIG", raising=False)
    assert os.path.samefile(B.parser().parse_args(["--batch", TB.BID]).routing, os.path.join(ROOT, "routing", "mrd-live.yaml"))
    rc, s, log, seen, _ = run_with(tmp_path)
    assert rc == 0 and s["routing"]["version"] == "mrd-live-2" and s["routing_source"].endswith("mrd-live.yaml")
    rt = seen[0].routing; assert rt.c10_primary() and rt.read_primary() and rt.chain("classify") == [f"medgemma_c:{TM.LIVE['medgemma']['classify']['adapter']}", "opus"] and rt.chain("read") == ["medgemma_r:live", "opus"]
    assert "readers" in dir(seen[0]) and "bedrock" not in seen[0].readers                      # the old Sonnet bedrock reader is dropped under the MedGemma reader


def test_rollback_is_one_env_change(tmp_path, monkeypatch):
    monkeypatch.setenv("ROUTING_CONFIG", "legacy")
    rc, s, log, seen, _ = run_with(tmp_path)
    assert rc == 0 and s["routing_source"] == "legacy" and s["routing"]["version"] != "mrd-live-2" and s["opus_fallback"] is None
    assert not seen[0].routing.c10_primary() and not seen[0].routing.read_primary()
    monkeypatch.setenv("ROUTING_CONFIG", os.path.join(ROOT, "classifier", "run", "routing.default.yaml"))      # the old default file path works too
    assert B.parser().parse_args(["--batch", TB.BID]).routing.endswith("routing.default.yaml")


def test_job_yaml_sets_routing_modal_secrets_and_no_secret_values():
    job = yaml.safe_load(open(os.path.join(ROOT, "deploy", "mrd-pipeline.job.yaml")))
    env = {e["name"]: e for e in job["spec"]["template"]["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env["ROUTING_CONFIG"]["value"] == "routing/mrd-live.yaml" and env["MRD_BEDROCK_AUTH"]["value"] == "oidc"
    assert env["MODAL_TOKEN_ID"]["valueFrom"]["secretKeyRef"]["name"] == "mrd-modal-token-id" and env["MODAL_TOKEN_SECRET"]["valueFrom"]["secretKeyRef"]["name"] == "mrd-modal-token-secret"
    assert os.path.isfile(os.path.join(ROOT, "routing", "mrd-live.yaml")) and "modal==" in open(os.path.join(ROOT, "requirements-prod.txt")).read()
    df = open(os.path.join(ROOT, "Dockerfile")).read(); assert "COPY routing/ routing/" in df and "requirements-prod.txt" in df
    sh = open(os.path.join(ROOT, "deploy", "modal_secret.sh")).read()
    assert "mrd-modal-token-id" in sh and "mrd-modal-token-secret" in sh and "roles/secretmanager.secretAccessor" in sh and "mrd-pipeline@clinical-infra.iam.gserviceaccount.com" in sh and "echo \"$(" not in sh


def test_no_sonnet_in_production_routing_and_job():
    y = yaml.safe_load(open(os.path.join(ROOT, "routing", "mrd-live.yaml")))
    for st, sc in y["stages"].items():
        names = list(sc.get("chain") or []) + list(sc.get("shadow") or []) + [b for v in (sc.get("page_types") or {}).values() for b in v]
        assert not [n for n in names if "sonnet" in n.lower()], (st, names)
    assert "sonnet" not in yaml.safe_dump(y).lower()      # whole config, comments excluded
    assert "sonnet" not in yaml.safe_dump(yaml.safe_load(open(os.path.join(ROOT, "deploy", "mrd-pipeline.job.yaml")))).lower()


def test_secrets_never_logged_or_summarised(tmp_path, monkeypatch):
    monkeypatch.setenv("MODAL_TOKEN_ID", CANARY_ID); monkeypatch.setenv("MODAL_TOKEN_SECRET", CANARY_SECRET)
    rc, s, log, seen, mirror = run_with(tmp_path, hooks_extra={"opus_check": lambda: {"available": False, "mode": "oidc", "reason": "RefreshError"}})
    blob = "\n".join(log) + json.dumps(s, default=str)
    for k in mirror.list(""): blob += open(os.path.join(mirror.root, k)).read() if hasattr(mirror, "root") and os.path.isfile(os.path.join(mirror.root, k)) else ""
    assert CANARY_ID not in blob and CANARY_SECRET not in blob and "CANARY" not in blob
    # the real check reports an exception TYPE only, never its message (a message can carry a token or a path)
    def boom(): raise RuntimeError("secret-token-abc123")
    r = opus_check.check(env={"MRD_BEDROCK_AUTH": "profile"}, sts=boom); assert r == {"available": False, "mode": "profile", "reason": "RuntimeError"} and "abc123" not in json.dumps(r)


def test_opus_unavailable_logged_once_and_recorded(tmp_path):
    rc, s, log, seen, _ = run_with(tmp_path, hooks_extra={"opus_check": lambda: {"available": False, "mode": "oidc", "reason": "RefreshError"}})
    assert rc == 0 and s["opus_fallback"] == {"available": False, "mode": "oidc", "reason": "RefreshError"}
    assert len([l for l in log if "opus fallback unavailable" in l]) == 1 and seen[0].opus_available is False


def test_opus_available_is_recorded_and_silent(tmp_path):
    rc, s, log, seen, _ = run_with(tmp_path, hooks_extra={"opus_check": lambda: {"available": True, "mode": "oidc", "reason": None}})
    assert s["opus_fallback"]["available"] is True and not [l for l in log if "unavailable" in l] and getattr(seen[0], "opus_available", True) is True


def test_real_check_fails_closed_without_grant(monkeypatch):
    from classifier import aws_federation as AF
    def deny(**k): raise PermissionError("403 iam.serviceAccounts.getOpenIdToken denied")
    monkeypatch.setattr(AF, "get_bedrock_session", deny)
    r = opus_check.check(env={"MRD_BEDROCK_AUTH": "oidc"}); assert r == {"available": False, "mode": "oidc", "reason": "PermissionError"}


def test_classify_without_opus_keeps_lowconf_for_review_never_filed_confident(tmp_path):
    c = TCC.attach(TCC.fake_pages(tmp_path, 40), fallback="opus"); c.opus_available = False; c.max_usd = 5.0; ids = sorted(C.page_ids(os.path.join(c.work, "routed", "pages")))
    ans = {i: TCC.reply("ADMISSION_SLIP", 0.99) for i in ids}; ans[ids[0]] = TCC.reply("OPD_RECORD", 0.85); ans[ids[1]] = {"error": "RuntimeError"}      # 0.85 is above the 0.6 review bar but under its code's own cut
    info = classify.run_classify(c, c10=TCC.FakeModal(ans))                                                # no opus= : the unavailable stand-in must be used (a real client would need Bedrock)
    rows = {r["id"]: r for r in read_jsonl(c.pages_jsonl)}
    assert rows[ids[0]]["decided_by"] == "medgemma_c10_lowconf" and "opus_error:OpusUnavailable" in rows[ids[0]]["fallback_reason"]
    assert rows[ids[1]]["form_code"] is None and rows[ids[1]]["decided_by"] == "unresolved"
    lab = {r["id"]: r for r in C.read_jsonl(os.path.join(c.work, "final_labels.jsonl"))}
    assert lab[ids[0]]["agreement"] < file_stage.LOW_AGREEMENT <= 0.6 and lab[ids[2]]["agreement"] >= 0.9       # the unsure page is flagged low (review), a confident page is not
    assert info["c10"]["decided_by_opus"] == 0


def test_read_without_opus_keeps_medgemma_text_lowconf(tmp_path):
    ctx, pages = TM.stage_ctx(tmp_path, max_usd=5.0); ctx.opus_available = False; ids = [p["id"] for p in pages]
    ans = {i: TM.res(0.97) for i in ids}; ans[ids[0]] = TM.res(0.1); ans[ids[1]] = {"error": "RuntimeError"}
    s = read_stage.run(ctx, mreader=TM.FakeModal(ans))                                                      # no opus=
    recs = {r["id"]: r for r in read_jsonl(ctx.read_out) if r["kind"] == "read"}
    assert recs[ids[0]]["read_backend"] == "medgemma_r_lowconf" and recs[ids[0]]["flags"]["read_lowconf"] and s["medgemma_reader"]["opus_pages"] == 0
    assert [p["id"] for p in read_jsonl(ctx.read_pending)] == [ids[1]]                                      # no text at all -> pending, nothing invented


def test_opus_clients_use_the_keyless_federation_in_oidc_mode(monkeypatch):
    from classifier import aws_federation as AF; from classifier.run.opus_blind import OpusBlind
    seen = []
    class S:
        def client(self, *a, **k): seen.append((a, k)); return "client"
    monkeypatch.setenv("MRD_BEDROCK_AUTH", "oidc"); monkeypatch.setattr(AF, "session", lambda profile_name=None, region_name=None, **k: (seen.append((profile_name, region_name)), S())[1])
    assert OpusBlind(sys_text="x").client() == "client" and M.OpusRead().client() == "client" and seen[0][1] == "ap-south-1" and seen[2][1] == "ap-south-1"      # never boto3.Session(profile) with no keys in the container


# ---- image format: both MedGemma stages send the training render
def big_png(path, size=(2000, 1400)):
    Image.new("RGB", size, (250, 250, 250)).save(path); return path


def test_page_jpeg_is_training_render(tmp_path):
    b = render.page_jpeg(big_png(str(tmp_path / "a.png")))
    im = Image.open(io.BytesIO(b)); assert im.format == "JPEG" and max(im.size) == 1600 and im.size == (1600, 1120)
    assert im.quantization[0][0] == Image.open(io.BytesIO(_q(85))).quantization[0][0] and im.quantization[0][0] != Image.open(io.BytesIO(_q(92))).quantization[0][0]
    small = render.page_jpeg(big_png(str(tmp_path / "s.png"), (800, 600))); assert Image.open(io.BytesIO(small)).size == (800, 600)      # never upscaled
    j = tmp_path / "t.jpg"; Image.new("RGB", (1200, 900)).save(j, "JPEG", quality=85); assert render.page_jpeg(str(j)) == j.read_bytes()    # a training-size jpg goes as is
    j2 = tmp_path / "u.jpg"; Image.new("RGB", (2400, 1000)).save(j2, "JPEG", quality=95); assert max(Image.open(io.BytesIO(render.page_jpeg(str(j2)))).size) == 1600


def _q(q):
    b = io.BytesIO(); Image.new("RGB", (64, 64)).save(b, "JPEG", quality=q); return b.getvalue()


def test_both_medgemma_stages_send_the_same_training_jpeg(tmp_path):
    assert K.page_jpeg is render.page_jpeg and M.page_jpeg is render.page_jpeg
    p = big_png(str(tmp_path / "x_0000.png")); sent = {}
    class FC:
        def classify(self, items): sent["c10"] = items; return {i: TCC.reply("ADMISSION_SLIP", 0.99) for i, _ in items}
    class FR:
        key = "ft/26b-readerA"
        def read(self, items): sent["read"] = items; return {i: TM.res(0.97) for i, _ in items}
    K.cascade({"x_0000": p}, FC(), TCC.thr()); M.read_cascade({"x_0000": p}, FR(), TM.thr())
    assert sent["c10"][0][1] == sent["read"][0][1] == render.page_jpeg(p)
    for b in (sent["c10"][0][1], sent["read"][0][1]): im = Image.open(io.BytesIO(b)); assert im.format == "JPEG" and max(im.size) <= 1600


def test_c10_render_matches_training_dpi(tmp_path):
    from PIL import Image
    import io
    from classifier.run.render import page_jpeg, C10_SCALE
    p = tmp_path / "p.png"; Image.new("RGB", (1240, 1754), "white").save(p)          # A4 at 150 dpi
    c10 = Image.open(io.BytesIO(page_jpeg(str(p), scale=C10_SCALE))); rd = Image.open(io.BytesIO(page_jpeg(str(p))))
    assert c10.size == (992, 1403)                                                    # = A4 at 120 dpi, the C10 training render
    assert max(rd.size) == 1600                                                       # reader: capped at 1600 as in build_train
