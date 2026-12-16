"""Run-b block lifts (V ruling 16 Dec 08:15): a run-b block MAY be lifted when the new full read resolves the conflict that caused it. No floor is
carried forward; every unit that was blocked and unlinked in run-b and is linked now is listed with the evidence, for the refuter's hand check.
Also: run-b linked units that are unlinked now, by new first reason."""
from collections import Counter
from .blocks import block_reasons, has_block
from ..resolver import doclevel as DL


def _key(r): return (r["file"], r["unit_sha256"])


def _read(row):
    pages = (row or {}).get("pages") or []
    g = lambda k: sorted({str(p.get(k)).strip() for p in pages if str(p.get(k) or "").strip()})
    return {"uhids": g("uhid"), "names": g("patient_name"), "ips": g("ip_number"), "age_sex": g("age_sex"), "pages_read": len(pages)}


def lifts(new_recs, runb_recs, rows_new, rows_old=None):
    """-> (list of lift rows, summary). rows_*: unit_sha256 -> identity row."""
    old = {_key(r): r for r in runb_recs}
    out, dropped = [], Counter()
    for r in new_recs:
        o = old.get(_key(r))
        if o is None: continue
        if r["status"] == "linked" and o["status"] != "linked" and has_block(o):
            out.append({"doc_id": r["unit_sha256"], "file": r["file"], "runb_reason": block_reasons(o), "runb_first_reason": DL.first_reason(o),
                        "new_individual_id": r.get("individual_id"), "new_patient_uhid": r.get("patient_uhid"), "new_rung": r.get("rung"), "new_flags": r.get("flags", []),
                        "evidence_new_read": _read(rows_new.get(r["unit_sha256"])), "evidence_runb_read": _read((rows_old or {}).get(r["unit_sha256"]))})
        elif r["status"] != "linked" and o["status"] == "linked":
            dropped[DL.first_reason(r) + ("+block" if has_block(r) and DL.first_reason(r) not in ("a_b_conflict", "mixed_identity", "name_mismatch", "outside_record") else "")] += 1
    return out, {"runb_blocked_now_linked": len(out), "runb_linked_now_unlinked": sum(dropped.values()), "runb_linked_now_unlinked_by_reason": dict(dropped.most_common())}
