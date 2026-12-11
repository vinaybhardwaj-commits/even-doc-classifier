"""USD meter with a hard cap, shared by the R3 / R4 / R5 model hooks. Persisted to a JSON file so a resumed run keeps
counting. Prices are $ per million tokens (input, output, cache read, cache write); Gemini is deliberately conservative."""
import json, os, threading

PRICE = {"son": (2.0, 10.0, 0.10, 2.5), "opus": (4.0, 20.0, 0.20, 5.0), "gem": (0.5, 3.0, 0.5, 0.5)}


RESERVE = {"son": 0.03, "opus": 0.05, "gem": 0.01}


class CapReached(RuntimeError):
    pass


class Meter:
    def __init__(self, cap_usd, path=None):
        self.cap, self.path, self._lk = float(cap_usd), path, threading.Lock()
        self.cost = {"usd": 0.0, "son": 0.0, "opus": 0.0, "gem": 0.0, "calls": 0}
        if path and os.path.exists(path):
            try: self.cost.update(json.load(open(path)))
            except (OSError, ValueError): pass

    def check(self, kind=None):
        """Raise when the next call could take spend past the cap (reserve = a generous cost of one call of that kind)."""
        if self.cost["usd"] + RESERVE.get(kind, 0.0) >= self.cap: raise CapReached(f"USD cap {self.cap} reached")

    def add(self, kind, inp=0, out=0, cache_read=0, cache_write=0):
        p = PRICE[kind]
        d = (inp * p[0] + out * p[1] + cache_read * p[2] + cache_write * p[3]) / 1e6
        with self._lk:
            self.cost["usd"] += d; self.cost[kind] += d; self.cost["calls"] += 1
            if self.path:
                tmp = self.path + ".tmp"
                with open(tmp, "w") as f: json.dump(self.cost, f)
                os.replace(tmp, self.path)
        return d
