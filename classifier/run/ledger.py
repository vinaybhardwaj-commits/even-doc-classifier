"""One spend ledger per run (out/ledger.jsonl): every paid stage charges it and asks it what is left, so --max-usd is a cap on the whole run.
Estimates are used where a stage cannot meter itself (pipeline titles/panel/escalate): they are flagged estimate=True. Append-only, torn lines ignored."""
import json, os, threading

# per-call USD estimates for stages with no meter of their own (from RCR 10-11 Dec 2026 runs and docs/PIPELINE.md); deliberately on the high side
EST = {"title": 0.002, "panel_cheap_call": 0.001, "sonnet_call": 0.012, "opus_call": 0.03, "identity_page": 0.002, "confirm_call": 0.004}


class Ledger:
    def __init__(self, path, cap):
        self.path, self.cap, self.lock = path, float(cap or 0.0), threading.Lock()

    def rows(self):
        out = []
        if os.path.exists(self.path):
            for l in open(self.path, encoding="utf-8"):
                try: out.append(json.loads(l))
                except ValueError: pass
        return out

    def spent(self): return sum(r.get("usd", 0.0) for r in self.rows())
    def remaining(self): return max(0.0, self.cap - self.spent())

    def charge(self, stage, usd, estimate=False, note=""):
        if usd <= 0: return
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with self.lock, open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"stage": stage, "usd": round(usd, 6), "estimate": estimate, "note": note}) + "\n")

    def record(self, stage, **fields):
        """zero-cost audit row (e.g. the resolver profile name + hash a stage ran with)"""
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with self.lock, open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"stage": stage, "usd": 0.0, "estimate": False, "note": "audit", **fields}) + "\n")

    def afford(self, unit_usd, n):
        """how many of n units (each unit_usd) fit in what is left"""
        return n if unit_usd <= 0 else min(n, int((self.remaining() + 1e-9) // unit_usd))

    def adopt(self, stage, total_usd, note="adopted"):
        """Bring the ledger up to total_usd for stage when a stage recorded spend elsewhere (summary files). Idempotent: only the missing part is charged."""
        missing = float(total_usd or 0) - self.by_stage().get(stage, 0.0)
        if missing > 1e-9: self.charge(stage, missing, note=note)

    def by_stage(self):
        d = {}
        for r in self.rows(): d[r["stage"]] = round(d.get(r["stage"], 0.0) + r["usd"], 6)
        return d


def _jsonl_cost(path):
    t = 0.0
    if os.path.exists(path):
        for l in open(path, encoding="utf-8"):
            try: t += float(json.loads(l).get("cost_usd", 0) or 0)
            except (ValueError, TypeError, AttributeError): pass
    return t


def _json_num(path, *keys):
    try: j = json.load(open(path))
    except (OSError, ValueError): return 0.0
    for k in keys:
        try:
            if k in j: return float(j[k] or 0)
        except (TypeError, ValueError): pass
    return 0.0


def for_ctx(ctx): return Ledger(ctx.p("ledger.jsonl"), ctx.max_usd)


def sync(ctx, led=None):
    """Adopt spend that earlier stages recorded only in their own files (read summary / reads.jsonl, resolver cost.json) so the ledger is the whole truth.
    Stages that charge the ledger themselves are not double counted: only the part above their ledger total is added."""
    led = led or for_ctx(ctx)
    led.adopt("read", max(_json_num(ctx.read_summary, "cost_usd", "usd", "total_cost_usd"), _jsonl_cost(ctx.read_out)), "from read summary/reads.jsonl")
    led.adopt("resolve", _json_num(ctx.p("resolve", "state", "cost.json"), "usd"), "from resolver cost.json")
    return led


class Gate:
    """Per-stage allowance for stages with no meter of their own: reserves EST cost per call against what the ledger had left at start.
    Calls past the allowance raise Capped (so the stage records error rows, never a paid call); take() books each call's estimate in the ledger before the call."""
    class Capped(RuntimeError): pass

    def __init__(self, led, stage):
        self.led, self.stage, self.left, self.used, self.calls, self.capped = led, stage, led.remaining(), 0.0, 0, False
        self.lock = threading.Lock()

    def take(self, usd):
        with self.lock:
            if self.left + 1e-12 < usd: self.capped = True; raise Gate.Capped("spend cap reached")
            self.left -= usd; self.used += usd; self.calls += 1
            self.led.charge(self.stage, usd, estimate=True, note="call")     # reserve-before-call: on disk before the paid call starts, so a kill never loses it

    def charge(self):
        """already booked per call in take(); returns the USD this gate booked (for stage info)"""
        u, self.used = self.used, 0.0
        return u
