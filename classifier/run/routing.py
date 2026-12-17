"""Per-stage model routing: which backend handles which page type, fallback chain, shadow mode. Config = routing.default.yaml (repo) or ref/routing.yaml (GCS, replaces it).
Default config = today's behaviour: the stages keep their own code paths, the router only (a) validates + records the config, (b) runs SHADOW backends and logs disagreements,
(c) is the tested fallback engine (`Router.run`) that a stage uses once a non-default chain is enabled. MedGemma backends are stubs behind one Modal endpoint, disabled by default."""
import base64, hashlib, json, os
import yaml

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "routing.default.yaml")
EXISTING = {"title_rule", "panel", "sonnet", "opus", "gemini"}
STAGES = ("classify", "read", "extract", "identity")
UNSURE = ("UNSURE", "UNKNOWN", "UNRESOLVED")


class RoutingError(Exception): pass
class BackendDisabled(RoutingError): pass


def parse_name(n):
    base, _, ver = str(n).partition(":")
    return base, (ver or None)


def load(path=None, ref_dir=None):
    """-> Routing. ref_dir/routing.yaml wins over the repo default (a whole-file override, so the active config is always one readable file)."""
    p = path or (os.path.join(ref_dir, "routing.yaml") if ref_dir and os.path.isfile(os.path.join(ref_dir, "routing.yaml")) else DEFAULT_PATH)
    raw = open(p, "rb").read()
    return Routing(yaml.safe_load(raw) or {}, source=p, digest=hashlib.sha256(raw).hexdigest()[:12])


class Routing:
    def __init__(self, cfg, source="<dict>", digest=""):
        self.cfg, self.source, self.digest = cfg, source, digest
        self.version = cfg.get("version")
        mg = cfg.get("medgemma") or {}
        self.medgemma_enabled = bool(mg.get("enabled", False)); self.endpoint_env = mg.get("endpoint_env", "MODAL_MEDGEMMA_URL"); self.adapters = mg.get("adapters") or {}
        self.c10 = mg.get("classify") or None            # the one MedGemma backend that may be a PRIMARY (classify stage only); see c10_primary()
        self.validate()

    def validate(self):
        for s, sc in (self.cfg.get("stages") or {}).items():
            if s not in STAGES: raise RoutingError(f"unknown stage {s!r}")
            names = list(sc.get("chain") or []) + list(sc.get("shadow") or []) + [b for v in (sc.get("page_types") or {}).values() for b in v]
            for n in names:
                base, ver = parse_name(n)
                if base in EXISTING: continue
                if base not in ("medgemma_c", "medgemma_r"): raise RoutingError(f"{s}: unknown backend {n!r}")
                if not ver: raise RoutingError(f"{s}: {n!r} needs a version (e.g. {base}:v1)")
                if (base == "medgemma_c") != (s == "classify"): raise RoutingError(f"{s}: {base} is not a {s} backend")
            if len(set(sc.get("chain") or [])) != len(sc.get("chain") or []): raise RoutingError(f"{s}: duplicate backend in chain")

    def c10_primary(self):
        """True when the classify chain starts with medgemma_c:<adapter> and the config names that adapter AND a thresholds file explicitly (the only MedGemma primary the batch runner accepts).
        Raises RoutingError for a half-configured c10 (so a typo never silently falls back to the old path or to an unthresholded model)."""
        ch = self.chain("classify")
        meds = [n for n in ch if parse_name(n)[0].startswith("medgemma")]
        if not meds or not self.c10: return False        # no explicit c10 block -> not a c10 primary (the batch runner's generic MedGemma-primary refusal applies)
        if ch[0] != meds[0] or len(meds) != 1 or parse_name(meds[0])[0] != "medgemma_c": raise RoutingError(f"classify: a MedGemma backend must be the single first entry of the chain, got {ch}")
        c, ver = self.c10, parse_name(meds[0])[1]
        if not self.medgemma_enabled: raise RoutingError("classify chain names MedGemma but medgemma.enabled is false")
        if not c or not c.get("adapter") or not c.get("thresholds") or not c.get("key"): raise RoutingError("classify chain names MedGemma but medgemma.classify lacks adapter / key / thresholds")
        if c["adapter"] != ver: raise RoutingError(f"classify: chain version {ver!r} != medgemma.classify.adapter {c['adapter']!r}")
        if not str(c.get("app", "mrd-medgemma")).startswith("mrd-"): raise RoutingError("medgemma.classify.app must be an mrd-* app (shared Modal workspace)")
        return True
    def c10_files(self):
        """absolute paths (relative ones resolve next to the routing file) of the thresholds and system-prompt files"""
        base = os.path.dirname(os.path.abspath(self.source)) if os.path.isfile(self.source) else os.getcwd(); c = self.c10 or {}
        f = lambda n: n if os.path.isabs(n) else os.path.join(base, n)
        return f(c["thresholds"]), f(c.get("system_prompt", "c10-system-prompt.txt"))
    def read_primary(self):
        """True when the read chain starts with medgemma_r:<label> and medgemma.read names the reader adapter AND (explicitly or by the default name) a thresholds file; the only MedGemma primary the batch
        runner accepts for the read stage. Raises RoutingError for a half-configured reader, or when a Sonnet backend appears anywhere in the classify / read chains (V 17 Dec 22:45: no Sonnet).
        One routing line swaps the reader: medgemma.read.adapter (key = ft/26b-<adapter>, thresholds = mrd-read-thresholds-<adapter>.json unless named explicitly)."""
        ch = self.chain("read"); meds = [n for n in ch if parse_name(n)[0].startswith("medgemma")]
        if not meds or not (self.cfg.get("medgemma") or {}).get("read"): return False
        names = [n for st in ("classify", "read") for n in self.chain(st) + [b for v in (self.stage(st).get("page_types") or {}).values() for b in v]]
        if any(parse_name(n)[0] == "sonnet" for n in names): raise RoutingError("a Sonnet backend is named in the classify / read chains; Sonnet is out of the pipeline")
        if ch[0] != meds[0] or len(meds) != 1 or parse_name(meds[0])[0] != "medgemma_r": raise RoutingError(f"read: a MedGemma backend must be the single first entry of the chain, got {ch}")
        for n in ch[1:]:
            if parse_name(n)[0] != "opus": raise RoutingError(f"read: the only backend after the MedGemma reader is opus, got {n!r}")
        if self.stage("read").get("page_types"): raise RoutingError("read: per-page-type chains are not allowed with the MedGemma reader (it reads every page; Opus only on UNSURE)")
        if not self.medgemma_enabled: raise RoutingError("read chain names MedGemma but medgemma.enabled is false")
        c = self.read_cfg()
        if not c.get("adapter"): raise RoutingError("read chain names MedGemma but medgemma.read lacks adapter")
        if not str(c.get("app", "mrd-medgemma")).startswith("mrd-"): raise RoutingError("medgemma.read.app must be an mrd-* app (shared Modal workspace)")
        if c.get("fallback", "opus") != "opus": raise RoutingError("medgemma.read.fallback must be opus")
        if float(c.get("max_fallback_share", 0.05)) > 0.05: raise RoutingError("medgemma.read.max_fallback_share may not exceed 0.05")
        return True
    def read_cfg(self):
        """medgemma.read with defaults filled in: key ft/26b-<adapter>, thresholds mrd-read-thresholds-<adapter>.json"""
        c = dict((self.cfg.get("medgemma") or {}).get("read") or {})
        if c.get("adapter"): c.setdefault("key", f"ft/26b-{c['adapter']}"); c.setdefault("thresholds", f"mrd-read-thresholds-{c['adapter']}.json")
        return c
    def read_files(self):
        """absolute path (relative resolves next to the routing file) of the read thresholds file"""
        base = os.path.dirname(os.path.abspath(self.source)) if os.path.isfile(self.source) else os.getcwd(); n = self.read_cfg()["thresholds"]
        return n if os.path.isabs(n) else os.path.join(base, n)
    def stage(self, s): return (self.cfg.get("stages") or {}).get(s) or {}
    def chain(self, s, page_type=None):
        sc = self.stage(s); return list((sc.get("page_types") or {}).get(page_type) or sc.get("chain") or [])
    def shadow(self, s): return list(self.stage(s).get("shadow") or [])
    def is_default_chain(self, s): return all(parse_name(n)[0] in EXISTING for n in self.chain(s) + [b for v in (self.stage(s).get("page_types") or {}).values() for b in v])
    def primary_uses_medgemma(self, s): return not self.is_default_chain(s)
    def describe(self):
        c10 = None
        if self.c10:
            c10 = {k: self.c10.get(k) for k in ("adapter", "app", "key", "gpu", "batch", "concurrency", "timeout_s")}
            try:
                t, sp = self.c10_files(); c10["thresholds_sha"] = hashlib.sha256(open(t, "rb").read()).hexdigest()[:12]; c10["system_prompt_sha"] = hashlib.sha256(open(sp, "rb").read()).hexdigest()[:12]
            except OSError: c10["thresholds_sha"] = None
        mread = None
        if (self.cfg.get("medgemma") or {}).get("read"):
            mread = {k: self.read_cfg().get(k) for k in ("adapter", "key", "app", "gpu", "batch", "concurrency", "timeout_s", "max_fallback_share", "fallback")}
            try: mread["thresholds_sha"] = hashlib.sha256(open(self.read_files(), "rb").read()).hexdigest()[:12]
            except (OSError, KeyError): mread["thresholds_sha"] = None
        return {"source": self.source, "digest": self.digest, "c10": c10, "mread": mread, "version": self.version, "medgemma_enabled": self.medgemma_enabled,
                "stages": {s: {"chain": self.chain(s), "shadow": self.shadow(s), "page_types": (self.stage(s).get("page_types") or {})} for s in (self.cfg.get("stages") or {})}}


class MedGemma:
    """Stub for the Modal endpoint: one base url, adapter by backend name, version in the request. Never called unless routing enables it AND the endpoint env is set."""
    def __init__(self, name, routing, post=None, env=os.environ):
        self.base, self.version = parse_name(name); self.name, self.routing, self.env = name, routing, env
        self.post = post
    def __call__(self, page):
        if not self.routing.medgemma_enabled: raise BackendDisabled(f"{self.name}: medgemma is disabled in the routing config")
        url = self.env.get(self.routing.endpoint_env)
        if not url: raise BackendDisabled(f"{self.name}: {self.routing.endpoint_env} is not set")
        body = {"adapter": self.routing.adapters.get(self.base, self.base), "version": self.version, "task": "classify" if self.base == "medgemma_c" else "read",
                "image_b64": base64.b64encode(page.get("image") or b"").decode(), "page_id": page.get("id")}
        if self.post is None: raise RoutingError("Modal client not wired yet (stub)")
        return self.post(url, body)


class Router:
    """backends: {name-without-version-or-with: callable(page)->{"answer": str|None, "confidence": float|None}}. medgemma names are built from the routing config when not supplied."""
    def __init__(self, routing, backends=None, log=None):
        self.r, self.b, self.log = routing, dict(backends or {}), log or (lambda r: None)
    def _call(self, name, page):
        fn = self.b.get(name) or self.b.get(parse_name(name)[0])
        if fn is None and parse_name(name)[0].startswith("medgemma"): fn = MedGemma(name, self.r)
        if fn is None: raise RoutingError(f"no backend wired for {name!r}")
        return fn(page)
    def run(self, stage, page, page_type=None):
        """Walk the chain; a backend that is disabled / errors / answers UNSURE or below min_confidence passes the page on. -> {"answer", "backend", "version", "tried": [...]}.
        Shadow backends run afterwards, are logged against the used answer and never change it."""
        sc = self.r.stage(stage); fb = set(sc.get("fallback_on") or UNSURE); bar = float(sc.get("min_confidence") or 0.0); tried, used = [], None
        for name in self.r.chain(stage, page_type):
            base, ver = parse_name(name)
            try: res = self._call(name, page)
            except Exception as e: tried.append({"backend": name, "outcome": f"error:{type(e).__name__}"}); continue
            ans, conf = res.get("answer"), res.get("confidence")
            if ans is None or str(ans).upper() in fb: tried.append({"backend": name, "outcome": "unsure"}); continue
            if conf is not None and conf < bar: tried.append({"backend": name, "outcome": "below_bar"}); continue
            tried.append({"backend": name, "outcome": "used"}); used = {"answer": ans, "backend": base, "version": ver, "confidence": conf}; break
        out = used or {"answer": None, "backend": None, "version": None, "confidence": None}
        out["tried"] = tried
        for name in self.r.shadow(stage):
            if not self.r.medgemma_enabled and parse_name(name)[0].startswith("medgemma"): continue      # disabled master switch: shadow never calls out
            try: sh = self._call(name, page); sa = sh.get("answer"); err = None
            except Exception as e: sa, err = None, type(e).__name__
            self.log({"stage": stage, "page": page.get("id"), "shadow": name, "used_backend": out["backend"], "used_answer": out["answer"], "shadow_answer": sa, "agree": sa == out["answer"], "error": err})
        return out


def run_shadow(routing, stage, rows, answer_of, backends, out_path, log=print, limit=None):
    """Shadow pass over finished stage output: rows = [{"id", ..., "image"?}], answer_of(row) = the answer the stage used. Writes disagreements (and errors) to out_path.
    -> {"shadow": [...], "pages": n, "disagreements": n, "errors": n}. Never changes stage output."""
    names = routing.shadow(stage)
    if not names: return {"shadow": [], "pages": 0, "disagreements": 0, "errors": 0}
    if not routing.medgemma_enabled: return {"shadow": names, "skipped": "medgemma disabled", "pages": 0, "disagreements": 0, "errors": 0}
    router = Router(routing, backends); n = dis = err = 0
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "a", encoding="utf-8") as f:
        for r in rows[:limit]:
            for name in names:
                n += 1
                try: sa = router._call(name, r).get("answer"); e = None
                except Exception as ex: sa, e = None, type(ex).__name__
                used = answer_of(r)
                if e: err += 1
                if e or sa != used:
                    dis += 0 if e else 1
                    f.write(json.dumps({"stage": stage, "page": r.get("id"), "shadow": name, "used": used, "shadow_answer": sa, "error": e}) + "\n")
    return {"shadow": names, "pages": n, "disagreements": dis, "errors": err}
