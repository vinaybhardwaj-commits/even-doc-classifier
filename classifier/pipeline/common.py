"""Shared plumbing: JSONL helpers, page ids, the global call budget and the memory guard. No network."""
import json, os, re, threading, time, zlib
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait

STAGES = ["fetch", "route", "titles", "tier", "panel", "escalate", "assemble", "novelty", "key"]
DEFAULT_STAGES = STAGES[:-1]          # key spends Opus money: only on request
CHEAP = ["gflash", "glite", "kimi", "qwen3vl", "gemma3", "mistral3", "novapro"]
ESCALATE = ["sonnet", "opus"]
CHEAP_AGREE, FULL_AGREE = 0.8, 0.6    # share of ALL models asked; an error row is a non-vote but stays in the denominator
CLAUDE_MAX_TOKENS = 600               # 120 truncated Opus JSON on 10 Dec 2026 (1,876 failures)
MAX_PASSES = 3


class Paths:
    def __init__(self, d, hospital=None):
        self.d, self.hospital = d, hospital
        j = lambda *a: os.path.join(d, *a)
        self.objects, self.routed, self.pages = j("objects"), j("routed"), j("routed", "pages")
        self.route_manifest, self.route_jsonl = j("route_manifest.jsonl"), j("routed", "route.jsonl")
        self.titles, self.tier1, self.tier2 = j("titles.jsonl"), j("tier1.jsonl"), j("tier2_ids.txt")
        self.panel_dir, self.escalate_ids = j("panel"), j("escalate_ids.txt")
        self.final, self.report = j("final_labels.jsonl"), j("report.json")
        self.proposals, self.key_dir, self.key_score = j("title_proposals.jsonl"), j("key"), j("key_score.json")

    def model_out(self, m): return os.path.join(self.panel_dir, f"cls_{m}.jsonl")


def read_jsonl(path):
    if not os.path.exists(path): return []
    out = []
    with open(path) as f:
        for l in f:
            try: out.append(json.loads(l))
            except ValueError: pass          # a torn last line from a killed run: that row is simply redone
    return out


def ok_ids(path):
    """Ids with at least one non-error row. Error rows are never results."""
    return {r["id"] for r in read_jsonl(path) if "error" not in r and "id" in r}


class JsonlWriter:
    def __init__(self, path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path):
            with open(path, "rb") as g:
                g.seek(-1, 2); torn = g.read(1) != b"\n"
            if torn:
                with open(path, "a") as g: g.write("\n")      # end a torn last line so the next row is not glued to it
        self.f, self.lock = open(path, "a"), threading.Lock()
    def write(self, row):
        with self.lock: self.f.write(json.dumps(row, ensure_ascii=False) + "\n"); self.f.flush()
    def close(self): self.f.close()
    def __enter__(self): return self
    def __exit__(self, *a): self.close()


def page_ids(pages_dir):
    """Page id = file stem of routed/pages/<sha256>_<index:04d>.png (index is 0-based)."""
    if not os.path.isdir(pages_dir): return {}
    return {os.path.splitext(f)[0]: os.path.join(pages_dir, f) for f in sorted(os.listdir(pages_dir)) if f.endswith((".png", ".jpg"))}


def split_id(pid):
    sha, _, idx = pid.rpartition("_")
    return sha, int(idx)


def region_of(pid, regions):
    """Stable hash split: every page belongs to exactly one region, so regions never overlap."""
    return regions[zlib.crc32(pid.encode()) % len(regions)]


def mem_available_kb():
    try:
        for l in open("/proc/meminfo"):
            if l.startswith("MemAvailable:"): return int(l.split()[1])
    except OSError: pass
    return 1 << 40


class MemGuard:
    """Pause new work while MemAvailable < min_gb (7 models x 16 workers OOM-killed a 45 GB host)."""
    def __init__(self, min_gb=4.0, meminfo=mem_available_kb, sleep=time.sleep, poll_s=5.0):
        self.min_kb, self.meminfo, self.sleep, self.poll_s, self.waits = int(min_gb * 1024 * 1024), meminfo, sleep, poll_s, 0
    def wait(self):
        while self.meminfo() < self.min_kb:
            self.waits += 1; self.sleep(self.poll_s)


def run_bounded(items, fn, concurrency, guard=None):
    """Run fn(item) with at most `concurrency` calls in flight in total, submitting lazily (never queues 100k futures).
    The guard is checked before each submit, so no new work starts while memory is short. Yields results as they finish."""
    guard = guard or MemGuard(meminfo=lambda: 1 << 40)
    it = iter(items); pending = set()
    with ThreadPoolExecutor(max(1, concurrency)) as ex:
        while True:
            while len(pending) < concurrency:
                try: item = next(it)
                except StopIteration: break
                guard.wait(); pending.add(ex.submit(fn, item))
            if not pending: return
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for fu in done: yield fu.result()


def parse_json_obj(t):
    t = t or ""; s, e = t.find("{"), t.rfind("}")
    if s < 0 or e < s: raise ValueError("no json: " + t[:60])
    return json.loads(t[s:e + 1])


def jpeg_for_model(path, max_side=1400):
    import fitz
    pm = fitz.Pixmap(path)
    if pm.alpha: pm = fitz.Pixmap(pm, 0)
    if max(pm.width, pm.height) > max_side:
        f = max_side / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width * f), int(pm.height * f), None)
    return pm.tobytes("jpeg", jpg_quality=80)


def wilson(k, n, z=1.96):
    if n == 0: return (0.0, 1.0)
    p = k / n; d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d; h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return (round(max(0.0, c - h), 4), round(min(1.0, c + h), 4))
