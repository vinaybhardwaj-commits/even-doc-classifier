"""Engine slots for reads produced outside this process (Max lanes, a fine-tuned model on Modal): teacher-schema rows -> readextract records.
Row: {page_id "<sha256>_<0000>", engine, transcription, fields, identity}. The slot name goes into route_reason ('external:<slot>')."""
from . import router, schemas
from .pipeline21 import PageResult

SLOTS = ("max-lanes", "modal-ft")


def valid_row(r):
    """A usable row: dict with a string page_id, a string transcription, and fields/identity each a dict or null."""
    return (isinstance(r, dict) and isinstance(r.get("page_id"), str) and isinstance(r.get("transcription"), str)
            and all(r.get(k) is None or isinstance(r.get(k), dict) for k in ("fields", "identity")))


def page_result(slot, row, page, doc_id, label, page_cls, doc_cls):
    """-> PageResult (cost 0). norm is None when the document's class has no extraction."""
    norm = None
    if router.extract_plan(doc_cls) is not None:
        norm = schemas.normalize(doc_cls, {"identity": row.get("identity") or {}, "fields": row.get("fields") or {}})
    flags = {"handwritten": router.label_hints(label).get("handwritten"), "kannada": None, "source": "external"}
    return PageResult(id=page["id"], doc_id=doc_id, label=label, page_cls=page_cls, engine=row.get("engine") or slot, route_reason=f"external:{slot}",
                      flags=flags, text=row["transcription"], norm=norm)
