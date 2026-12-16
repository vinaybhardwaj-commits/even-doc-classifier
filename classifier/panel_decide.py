"""Production decision module for page classification and blank-page checks by a vision-model panel.

classify_page(image_bytes, title_hint) -> {form_code, l1_class, decided_by, agreement, votes}
  1. title_rule       printed title is in the form catalogue -> no model calls
  2. panel_cheap      7 cheap models in parallel; >= cheap_agree of valid answers agree
  3. panel_full       add Sonnet + Opus; top answer has >= full_agree of ALL models asked (9)
  4. opus_adjudicator blind Opus referee between the top two candidates (same logic as v3_adjudicate.py)
is_blank(image_bytes) -> {blank, decided_by, ...}: pixel stage first, then non-Claude models vote.

All thresholds, model lists and the registry live in panel_config.json (or a dict passed to Panel).
Nothing here touches the network unless a real caller is built; tests inject stub callers.
Caller contract: caller(image_bytes, system_text, user_text) -> reply text (may raise).
"""
import csv, json, os, random, re, sys, threading, time, collections
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0, HERE)
CONFIG_PATH = os.path.join(HERE, "panel_config.json")
CAT_CSV = os.path.join(HERE, "..", "taxonomy", "form_catalogue.csv")
L2_CSV = os.path.join(HERE, "..", "taxonomy", "even_document_lexicon_l2_ehrc_paper.csv")

BLANK_PROMPT = ("You look at one scanned page from an Indian hospital inpatient file. Decide two things.\n"
 "blank: true when the page carries a printed form or template but nothing has been filled in (no handwriting, no entered values, no signatures, no stickers), "
 "or the page is empty, a separator sheet or a scanner target. A form with even a few handwritten entries is NOT blank.\n"
 "struck_through: true when the filled content is cancelled by large crossing lines, a big X, or 'cancelled'/'not applicable' written across it.\n"
 'Reply with only this JSON, no other words: {"blank": true|false, "struck_through": true|false}')


def load_config(path=None):
    return json.load(open(path or CONFIG_PATH))


from title_map import norm as norm_title, load_title_map  # shared with v3_tier.py


def load_catalogue():
    """-> (title2form, codes, form2l1). Mirrors v3_tier.py's title map; NOT_A_FORM_TITLE never decides."""
    rows = list(csv.DictReader(open(CAT_CSV)))
    title2form = load_title_map(rows=rows)
    codes = {r["form_code"] for r in rows if r["form_code"] != "NOT_A_FORM_TITLE"}
    form2l1 = {r["form_code"]: r["l1_class"] for r in csv.DictReader(open(L2_CSV))}
    return title2form, codes, form2l1


# ------------------------------------------------------------------ parsing
def parse_form_code(text, codes, merge=None):
    """-> (status, form_code). status: ok | unknown_code | junk."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m: return "junk", None
    try: c = json.loads(m.group(0)).get("form_code")
    except Exception: return "junk", None
    if not isinstance(c, str) or not c.strip(): return "junk", None
    c = (merge or {}).get(c.strip(), c.strip())
    return ("ok", c) if c in codes else ("unknown_code", c[:60])


def parse_blank(text):
    """-> (status, blank_or_struck: bool|None)."""
    m = re.search(r"\{.*?\}", text or "", re.S)
    if not m: return "junk", None
    try: j = json.loads(m.group(0))
    except Exception: return "junk", None
    if not isinstance(j, dict) or not isinstance(j.get("blank"), bool): return "junk", None
    st = j.get("struck_through", False)
    if not isinstance(st, bool): return "junk", None  # "false" the string must not count as a vote
    return "ok", j["blank"] or st


# ------------------------------------------------------------------ real callers (lazy imports; never used in tests)
def _fmt(b): return "png" if b[:4] == b"\x89PNG" else "jpeg"


def max_tokens_for(name, role, toks):
    """role: blank | classify | referee. Referee gets its own budget (v3_adjudicate used 500)."""
    if role == "referee": return toks["referee"]
    if role == "classify": return max(toks["classify"], toks.get(name, 0))
    return toks.get(name, toks["default"])


def make_caller(name, cfg, role="blank"):
    m, cc = cfg["models"][name], cfg["call"]
    toks = cc["max_tokens"]
    if m["provider"] == "vertex":
        from google import genai; from google.genai import types
        client = genai.Client(vertexai=True, project=m["project"], location=m["region"], http_options=types.HttpOptions(timeout=int(cc["timeout_s"] * 1000)))
        def call(b, system, user):
            r = client.models.generate_content(model=m["model_id"], contents=[types.Part.from_bytes(data=b, mime_type="image/" + _fmt(b)), system + "\n" + user],
                                               config=types.GenerateContentConfig(temperature=m["temperature"]))
            return r.text
        return call
    import boto3
    try: from classifier.aws_federation import session as _bsess
    except ImportError: from aws_federation import session as _bsess
    from botocore.config import Config
    rt = _bsess(profile_name=cc["aws_profile"]).client("bedrock-runtime", region_name=m["region"],
            config=Config(read_timeout=cc["timeout_s"], retries={"max_attempts": 1}, user_agent_extra=cc["session_name"]))
    def call(b, system, user):
        sysb = [{"text": system}] + ([{"cachePoint": {"type": "default"}}] if m["cache_point"] else [])
        inf = {"maxTokens": max_tokens_for(name, role, toks)}
        if m["temperature"] is not None: inf["temperature"] = m["temperature"]
        r = rt.converse(modelId=m["model_id"], system=sysb, inferenceConfig=inf,
                        messages=[{"role": "user", "content": [{"image": {"format": _fmt(b), "source": {"bytes": b}}}, {"text": user}]}])
        return next((x["text"] for x in r["output"]["message"]["content"] if "text" in x), "")
    return call


def _call_with_timeout(fn, args, timeout):
    box = {}
    def run():
        try: box["v"] = fn(*args)
        except BaseException as e: box["e"] = e
    t = threading.Thread(target=run, daemon=True); t.start(); t.join(timeout)
    if t.is_alive(): raise TimeoutError(f"no reply in {timeout}s")
    if "e" in box: raise box["e"]
    return box["v"]


# ------------------------------------------------------------------ panel
class Panel:
    def __init__(self, cfg=None, caller_for=None, catalogue=None, pixel_fn=None, audit=None, sleep=time.sleep):
        self.cfg = cfg or load_config()
        self._caller_for = caller_for or (lambda n, role: make_caller(n, self.cfg, role))  # injected: caller_for(name, role)
        self._callers = {}; self._lock = threading.RLock()
        self.title2form, self.codes, self.form2l1 = catalogue or load_catalogue()
        self.pixel_fn = pixel_fn; self.audit = audit; self.sleep = sleep
        self._prompt = None

    def caller(self, name, role):
        with self._lock:
            if (name, role) not in self._callers: self._callers[(name, role)] = self._caller_for(name, role)
            return self._callers[(name, role)]

    def _cls_prompt(self):
        with self._lock:
            if self._prompt is None:
                import v3_readers  # same catalogue prompt the experiment used
                text, _ = v3_readers.catalogue_prompt("forms")
                self._prompt = text + '\nReply with only this JSON, no other words: {"form_code": "<code>"}'
            return self._prompt

    # one model, with retries and a per-attempt timeout; returns a vote record, never raises.
    # Every attempt is logged with a timestamp. A timed-out call cannot be killed: its daemon thread runs on
    # until the client's own 90 s timeout; the vote is already recorded as an error by then.
    def _one(self, name, image, system, user, parse, role="classify"):
        cc = self.cfg["call"]; log = []; last = None
        n = max(1, int(cc["retries"]))
        for k in range(n):
            t0 = time.time(); raw = None
            try:
                raw = _call_with_timeout(self.caller(name, role), (image, system, user), cc["timeout_s"])
                status, val = parse(raw)
                log.append({"n": k + 1, "t": round(t0, 3), "status": status, "raw": (raw or "")[:80]})
                last = {"model": name, "status": status, "value": val, "attempts": k + 1, "raw": (raw or "")[:80]}
                if status == "ok": break
            except Exception as e:
                log.append({"n": k + 1, "t": round(t0, 3), "status": "error", "error": type(e).__name__ + ": " + str(e)[:100]})
                last = {"model": name, "status": "error", "value": None, "attempts": k + 1, "error": log[-1]["error"]}
            if k < n - 1: self.sleep(cc["backoff_s"] * (k + 1))
        return dict(last, attempt_log=log, ts=round(time.time(), 3))

    def ask(self, names, image, system, user, parse, role="classify"):
        """Parallel; each vote is audited and appended the moment it completes (completion order)."""
        votes = []
        if not names: return votes
        with ThreadPoolExecutor(min(self.cfg["call"]["workers"], len(names))) as ex:
            for fu in as_completed([ex.submit(self._one, n, image, system, user, parse, role) for n in names]):
                v = fu.result(); votes.append(v)
                if self.audit: self.audit(v)
        return votes

    # ---------------------------------------------------------- classification
    def classify_page(self, image_bytes, title_hint=None):
        c = self.cfg["classify"]; merge = c.get("merge", {})
        form = self.title2form.get(norm_title(title_hint))
        if form and form != "NOT_A_FORM_TITLE":
            return self._result(form, "title_rule", 1.0, [])
        sysm = self._cls_prompt(); user = "Classify this page. Reply with only the JSON object, no other words."
        parse = lambda t: parse_form_code(t, self.codes, merge)
        votes = self.ask(c["cheap_models"], image_bytes, sysm, user, parse)
        top, n_top, n_valid = self._top(votes)
        n_cheap = len(c["cheap_models"])  # errors, junk and unknown codes count as non-agreeing (as in the experiment)
        if n_valid >= c["cheap_min_valid"] and n_top / n_cheap >= c["cheap_agree"]:
            return self._result(top, "panel_cheap", n_top / n_cheap, votes)
        votes += self.ask(c["full_extra_models"], image_bytes, sysm, user, parse)
        total = len(c["cheap_models"]) + len(c["full_extra_models"])
        top, n_top, n_valid = self._top(votes)
        if top is not None and n_top / total >= c["full_agree"]:
            return self._result(top, "panel_full", n_top / total, votes)
        cands = [k for k, _ in collections.Counter(v["value"] for v in votes if v["status"] == "ok").most_common(2)]
        if not cands: return self._result(None, "unresolved", 0.0, votes)
        code = self._referee(image_bytes, cands, votes)
        if code is None:  # referee failed: fall back to the plurality, say so
            return self._result(top, "panel_fallback", n_top / total, votes)
        return self._result(code, "opus_adjudicator", n_top / total, votes)

    @staticmethod
    def _top(votes):
        cnt = collections.Counter(v["value"] for v in votes if v["status"] == "ok")
        if not cnt: return None, 0, 0
        top, n = cnt.most_common(1)[0]
        return top, n, sum(cnt.values())

    def _referee(self, image, cands, votes):
        name = self.cfg["classify"]["referee_model"]
        c = list(cands); random.Random(hash_seed(image)).shuffle(c)  # blind: order carries no signal
        system = self._cls_prompt().rsplit("\nReply with only", 1)[0] + "\nTwo readers disagreed on this page. Their candidates are given; choose one of them or a better code from the catalogue."
        user = (f"candidate A: {c[0]}\n" + (f"candidate B: {c[1]}\n" if len(c) > 1 else "") +
                'Reply with only the JSON object, no other words: {"form_code": "<code>", "blank": true|false}')
        merge = self.cfg["classify"].get("merge", {})
        v = self._one(name, image, system, user, lambda t: parse_form_code(t, self.codes, merge), role="referee")
        v = dict(v, role="referee", candidates=c)
        votes.append(v)
        if self.audit: self.audit(v)
        return v["value"] if v["status"] == "ok" else None

    def _result(self, form, decided_by, agreement, votes):
        return {"form_code": form, "l1_class": self.form2l1.get(form, form) if form else None,
                "decided_by": decided_by, "agreement": round(agreement, 3), "votes": votes}

    # ---------------------------------------------------------- blank check
    def is_blank(self, image_bytes):
        b = self.cfg["blank"]
        with self._lock:
            if self.pixel_fn is None: self.pixel_fn = default_pixel_fn
        verdict, ink = self.pixel_fn(image_bytes)
        if verdict != "unsure":
            return {"blank": verdict == "blank", "decided_by": "pixel", "ink": round(ink, 3), "votes": []}
        votes = self.ask(b["vote_models"], image_bytes, BLANK_PROMPT, "Judge this page. JSON only.", parse_blank, role="blank")
        ok = [v for v in votes if v["status"] == "ok"]
        if len(ok) < b["min_valid"]:
            return {"blank": None, "decided_by": "unresolved", "ink": round(ink, 3), "votes": votes}
        yes = sum(v["value"] for v in ok)
        return {"blank": yes >= b["min_votes"], "decided_by": "panel_blank_vote", "ink": round(ink, 3), "votes": votes, "blank_votes": yes}


def hash_seed(b):
    import zlib
    return zlib.crc32(b[:4096])


def default_pixel_fn(image_bytes):
    """blank.pixel_test on a decoded image (cv2 imported lazily)."""
    import numpy as np, cv2, blank
    g = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_GRAYSCALE)
    if g is None: raise ValueError("cannot decode image")
    return blank.pixel_test(g, gray_diag=g)


_default = None; _default_lock = threading.Lock()
def _panel():
    global _default
    with _default_lock:
        if _default is None: _default = Panel()
        return _default

def classify_page(image_bytes, title_hint=None): return _panel().classify_page(image_bytes, title_hint)
def is_blank(image_bytes): return _panel().is_blank(image_bytes)
