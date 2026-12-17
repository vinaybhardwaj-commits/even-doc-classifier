"""Engine slots for reads produced outside this process (Max lanes, a fine-tuned model on Modal): teacher-schema rows -> readextract records.
Row: {page_id "<sha256>_<0000>", engine, transcription, fields, identity}. The slot name goes into route_reason ('external:<slot>')."""
from . import router, schemas
from .pipeline21 import PageResult

SLOTS = ("max-lanes", "modal-ft", "medgemma_r")


def valid_row(r):
    """A usable row: dict with a string page_id, a string transcription, and fields/identity each a dict or null."""
    return (isinstance(r, dict) and isinstance(r.get("page_id"), str) and isinstance(r.get("transcription"), str)
            and all(r.get(k) is None or isinstance(r.get(k), dict) for k in ("fields", "identity")))


def page_result(slot, row, page, doc_id, label, page_cls, doc_cls):
    """-> PageResult (cost 0). norm is None when the document's class has no extraction."""
    norm = None
    if router.extract_plan(doc_cls) is not None and not row.get("no_fields"):      # no_fields: the reader returned text only (MedGemma reader without a fields pass): no empty extract is invented
        norm = schemas.normalize(doc_cls, {"identity": row.get("identity") or {}, "fields": row.get("fields") or {}})
    flags = {"handwritten": router.label_hints(label).get("handwritten"), "kannada": None, "source": "external", **(row.get("meta") or {})}      # meta: read_backend / medgemma_conf / read_fallback_reason / decided_by ... (MedGemma reader slot)
    return PageResult(id=page["id"], doc_id=doc_id, label=label, page_cls=page_cls, engine=row.get("engine") or slot, route_reason=f"external:{slot}",
                      flags=flags, text=row["transcription"], norm=norm, cost=float(row.get("cost_usd") or 0.0), in_tok=int(row.get("in_tok") or 0), out_tok=int(row.get("out_tok") or 0))
