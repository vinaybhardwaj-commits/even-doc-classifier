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


# ---- reader A runaway guard: stop + flag a page whose output is far longer than expected or that repeats lines
EXPECTED_CHARS = 1500       # default expected read length (chars); pages are flagged above 3x. Median own-scan read is ~1.1k chars; pass the real expectation when the caller has one (page type, OCR text layer length)
def _norm_line(l: str) -> str: return re.sub(r"[\W_]+", "", l).lower()
def repeats_lines(text: str, run: int = 4, min_lines: int = 12, uniq: float = 0.5) -> bool:
    """>= `run` identical consecutive non-trivial lines, or (over >= min_lines non-empty lines) fewer than `uniq` distinct lines"""
    L = [_norm_line(l) for l in text.split("\n") if l.strip()]
    L = [l for l in L if len(l) >= 3]
    c = 1
    for a, b in zip(L, L[1:]):
        c = c + 1 if a == b else 1
        if c >= run: return True
    return len(L) >= min_lines and len(set(L)) < uniq * len(L)
def runaway(text: str, finish: str | None = None, expected_chars: int | None = None, factor: float = 3.0):
    """-> None (fine) or the reason: 'length_cap' (hit max_tokens), 'too_long' (> factor x expected chars), 'repeat_lines', 'tail_loop'"""
    if finish == "length": return "length_cap"
    if len(text) > factor * (expected_chars or EXPECTED_CHARS): return "too_long"
    if repeats_lines(text): return "repeat_lines"
    if _tail_repeat(collapse_runs(text)) is not None: return "tail_loop"
    return None
def stop_tokens(expected_chars: int | None = None, factor: float = 3.0, chars_per_token: float = 1.6) -> int:
    """decode-time stop: max_tokens that corresponds to factor x expected chars (Kannada is ~1.6 chars/token on the Gemma tokenizer; English is higher, so this is generous)"""
    return int(factor * (expected_chars or EXPECTED_CHARS) / chars_per_token) + 64
