"""EXTRACT stage: direct on the page images (never OCR text). LAB_REPORT = Flash first, Sonnet on escalation."""
import json, re, difflib
from . import schemas, router
from .engines import CallFailed

MAX_PAGES_PER_CALL = 10


def parse_obj(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        j = json.loads(m.group(0))
    except Exception:
        return None
    return j if isinstance(j, dict) and ("identity" in j or "fields" in j) else None


def _alnum(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def identity_disagrees(identity, read_text):
    """Flash's identity vs the transcription of the same pages. Used only as a consistency check, never as the source of fields."""
    if not read_text or not read_text.strip():
        return False
    hay = _alnum(read_text)
    u = _alnum(identity.get("uhid"))
    if u and len(u) >= 4 and u not in hay:
        return True
    toks = [t for t in re.findall(r"[a-z]{3,}", (identity.get("patient_name") or "").lower())]
    words = re.findall(r"[a-z]{3,}", read_text.lower())
    for t in toks:  # each name token must appear (fuzzily) in the transcription
        if t not in hay and not difflib.get_close_matches(t, words, n=1, cutoff=0.8):
            return True
    return False


def _same(a, b):
    if isinstance(a, list):
        return sorted(json.dumps(x, sort_keys=True).lower() for x in a) == sorted(json.dumps(x, sort_keys=True).lower() for x in (b or []))
    return (a or "").strip().lower() == (b or "").strip().lower() if isinstance(a, str) else a == b


def _merge(norms):
    """Chunked multi-page documents: first non-empty scalar wins, lists concatenate (de-duplicated)."""
    out = norms[0]
    for n in norms[1:]:
        for sec in ("identity", "fields"):
            for k, v in n[sec].items():
                cur = out[sec][k]
                if isinstance(v, list):
                    out[sec][k] = cur + [x for x in v if x not in cur]
                elif schemas.is_empty(cur):
                    out[sec][k] = v
    return out


EXTRACT_MAX_TOKENS = 16000
CHUNK = {"LAB_REPORT": 3}   # lab documents list many rows per page: smaller chunks keep the JSON under the output limit


def _run_chunk(engine, cls, system, imgs):
    """-> list of (norm, cost, in, out). A chunk whose JSON is cut off at max_tokens is split in half (never retried identically).
    The cost of every call, including the truncated one and a sibling half that succeeded, is carried on the result or the exception."""
    try:
        r = engine.invoke(system, imgs, "Extract the fields from these pages.", validate=lambda t: parse_obj(t) is not None, max_tokens=EXTRACT_MAX_TOKENS)
        return [(schemas.normalize(cls, parse_obj(r.text)), r.cost_usd, r.in_tok, r.out_tok)]
    except CallFailed as e:
        if not (e.truncated and len(imgs) > 1):
            raise
        h = len(imgs) // 2
        res = []
        for part in (imgs[:h], imgs[h:]):
            try:
                res += _run_chunk(engine, cls, system, part)
            except CallFailed as e2:
                e2.cost_usd += e.cost_usd + sum(x[1] for x in res)
                raise
        n, c, i, o = res[0]
        res[0] = (n, c + e.cost_usd, i, o)
        return res


def run_engine(engine, cls, images):
    """One engine over the document's pages (chunked). Returns (normalised, cost_usd, in_tok, out_tok). Raises CallFailed."""
    system = schemas.system_prompt(cls)
    size = CHUNK.get(cls, MAX_PAGES_PER_CALL)
    parts, cost = [], 0.0
    for s in range(0, len(images), size):
        try:
            res = _run_chunk(engine, cls, system, images[s:s + size])
        except CallFailed as e:
            e.cost_usd += cost
            raise
        parts += res
        cost += sum(x[1] for x in res)
    return _merge([p[0] for p in parts]), sum(p[1] for p in parts), sum(p[2] for p in parts), sum(p[3] for p in parts)


def _field_records(cls, final, engine, other=None, other_engine=None):
    """Per-field {value, engine, confidence}. Heuristic confidence: 0 empty; 1.0 two engines agree; 0.7 one engine (or they differ)."""
    rec = {}
    for sec in ("identity", "fields"):
        rec[sec] = {}
        for k, v in final[sec].items():
            if schemas.is_empty(v):
                conf = 0.0
            elif other is not None and _same(v, other[sec][k]):
                conf = 1.0
            else:
                conf = 0.7
            rec[sec][k] = {"value": v, "engine": engine, "confidence": conf}
    return rec


def doc_confidence(cls, rec):
    req = schemas.required(cls)
    return round(sum(rec[s][k]["confidence"] for s, k in req) / len(req), 3)


def extract_document(engines, cls, images, read_text=None):
    """engines: name -> Engine. Returns the extract record body (no ids). Raises CallFailed when no engine produced a valid answer."""
    primary, escalate = router.extract_plan(cls)
    calls, reasons = [], []
    cost = 0.0
    first = None
    try:
        first = run_engine(engines[primary], cls, images)
        calls.append({"engine": primary, "cost_usd": round(first[1], 6), "in_tok": first[2], "out_tok": first[3], "role": "primary"})
        cost += first[1]
    except CallFailed as e:
        cost += e.cost_usd
        calls.append({"engine": primary, "cost_usd": round(e.cost_usd, 6), "role": "primary_failed"})
        if not escalate:
            raise CallFailed(str(e), cost, primary)
        reasons.append("primary_failed")
    final, final_engine, other = (first[0], primary, None) if first else (None, None, None)
    if first and escalate:
        miss = schemas.missing_required(cls, first[0])
        reasons += [f"missing:{m}" for m in miss]
        if identity_disagrees(first[0]["identity"], read_text):
            reasons.append("identity_disagrees_with_read")
    if escalate and reasons:
        try:
            second = run_engine(engines[escalate], cls, images)
        except CallFailed as e:
            cost += e.cost_usd
            calls.append({"engine": escalate, "cost_usd": round(e.cost_usd, 6), "role": "escalation_failed"})
            if final is None:
                raise CallFailed(str(e), cost, escalate)
        else:
            cost += second[1]
            calls.append({"engine": escalate, "cost_usd": round(second[1], 6), "in_tok": second[2], "out_tok": second[3], "role": "escalation"})
            other, final, final_engine = (first[0] if first else None), second[0], escalate
    rec = _field_records(cls, final, final_engine, other, primary)
    return {"engine": final_engine, "escalated": bool(escalate and reasons), "escalation_reasons": reasons, "calls": calls,
            "cost_usd": round(cost, 6), "confidence": doc_confidence(cls, rec), "identity": rec["identity"], "fields": rec["fields"]}
