"""One spend ledger per run (out/ledger.jsonl): every paid stage charges it and asks it what is left, so --max-usd is a cap on the whole run.
Estimates are used where a stage cannot meter itself (pipeline titles/panel/escalate): they are flagged estimate=True. Append-only, torn lines ignored."""
import json, os, threading

# per-call USD estimates for stages with no meter of their own (from RCR 10-11 Dec 2026 runs and docs/PIPELINE.md); deliberately on the high side
EST = {"title": 0.002, "panel_cheap_call": 0.001, "sonnet_call": 0.012, "opus_call": 0.03, "identity_page": 0.002}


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

    def afford(self, unit_usd, n):
        """how many of n units (each unit_usd) fit in what is left"""
        return n if unit_usd <= 0 else min(n, int(self.remaining() // unit_usd))

    def by_stage(self):
        d = {}
        for r in self.rows(): d[r["stage"]] = round(d.get(r["stage"], 0.0) + r["usd"], 6)
        return d


def for_ctx(ctx): return Ledger(ctx.p("ledger.jsonl"), ctx.max_usd)
