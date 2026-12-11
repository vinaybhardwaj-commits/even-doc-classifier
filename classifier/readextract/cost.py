"""Cost meter (hard cap with reservations) and the global concurrency limiter shared by all engines."""
import threading

# USD per 1M tokens (input, output). Assumed list prices from the OCR bake-off, UNVERIFIED.
PRICES = {"opus": (5.0, 25.0), "sonnet": (3.0, 15.0), "gflash": (0.30, 2.50)}
FLAT_PER_CALL = {"docai": 0.0015}  # Document AI: per page, no tokens
# Pre-call reservation per image sent (USD). Deliberately above the measured mean so the cap cannot be overshot by in-flight calls.
EST_PER_IMAGE = {"opus": 0.08, "sonnet": 0.05, "gflash": 0.015, "docai": 0.0015}


class BudgetExceeded(Exception):
    pass


def call_cost(engine, in_tok, out_tok):
    if engine in FLAT_PER_CALL:
        return FLAT_PER_CALL[engine]
    pi, po = PRICES[engine]
    return (in_tok * pi + out_tok * po) / 1e6


class CostMeter:
    """spent + reserved (in-flight estimates) never exceeds max_usd; reserve() raises BudgetExceeded otherwise."""

    def __init__(self, max_usd=None, spent=0.0):
        self.max_usd = max_usd
        self.spent = spent
        self.reserved = 0.0
        self.by_engine = {}
        self.lock = threading.Lock()

    def reserve(self, est):
        with self.lock:
            if self.max_usd is not None and self.spent + self.reserved + est > self.max_usd:
                raise BudgetExceeded(f"cap {self.max_usd} usd: spent {self.spent:.4f} + in-flight {self.reserved:.4f} + next {est:.4f}")
            self.reserved += est

    def settle(self, est, engine, actual):
        with self.lock:
            self.reserved -= est
            self.spent += actual
            e = self.by_engine.setdefault(engine, {"calls": 0, "usd": 0.0})
            e["calls"] += 1
            e["usd"] += actual

    def release(self, est):
        with self.lock:
            self.reserved -= est


class Limiter:
    """One semaphore for every engine call in the process (default 24) so t4 does not run out of memory. Tracks peak."""

    def __init__(self, cap=24):
        self.cap = cap
        self.sem = threading.BoundedSemaphore(cap)
        self.lock = threading.Lock()
        self.cur = 0
        self.peak = 0

    def __enter__(self):
        self.sem.acquire()
        with self.lock:
            self.cur += 1
            self.peak = max(self.peak, self.cur)

    def __exit__(self, *a):
        with self.lock:
            self.cur -= 1
        self.sem.release()
