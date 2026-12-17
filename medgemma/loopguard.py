"""Repetition-loop guard for MedGemma output. Pure python, no PHI. Used by the Modal batch path and by the router entry.
detect(text, finish) -> bool; clean(text) -> text with degenerate tails removed; """
import re
_RUN = re.compile(r"([.\-_=*~·•\s|])\1{11,}")          # long runs of one filler char (dotted lines)
def collapse_runs(t: str, keep: int = 12) -> str:
    return _RUN.sub(lambda m: m.group(1) * keep if m.group(1).strip() else m.group(1) * 2, t)
def _tail_repeat(t: str, min_reps: int = 6, max_unit: int = 200):
    """smallest unit u (len 3..max_unit) such that the tail of t is u repeated >= min_reps times -> (start_index, unit) or None"""
    n = len(t)
    for L in range(3, max_unit + 1):
        need = L * min_reps
        if n < need: break
        u = t[-L:]
        k = 1
        while t.endswith(u * (k + 1)) : k += 1
        if k >= min_reps: return n - L * k, u
    return None
def detect(text: str, finish: str | None = None) -> bool:
    if finish == "length": return True
    return _tail_repeat(collapse_runs(text)) is not None
def clean(text: str) -> str:
    t = collapse_runs(text)
    r = _tail_repeat(t)
    if r: t = t[: r[0] + len(r[1])]      # keep one copy of the loop unit
    # repeated identical lines (>3 in a row) -> keep 3
    out, prev, c = [], None, 0
    for ln in t.split("\n"):
        c = c + 1 if ln == prev and ln.strip() else 1
        prev = ln
        if c <= 3: out.append(ln)
    return "\n".join(out)
