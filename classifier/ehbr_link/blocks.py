"""'Keep every existing block': a unit whose reasons, in ANY rung (not just the first), carry a block is never touched by uhidfix, propagate or noreg."""
BLOCK_REASONS = {"a_b_conflict", "ab_disagree", "b_link_refused_a_mixed_identity", "mixed_identity", "outside_record", "name_mismatch", "age_contradiction",
                 "sex_contradiction", "relationship_name", "name_disagrees", "folder_only_name_disagrees", "page_name_other_person"}


def _strip(x):
    x = str(x)
    return x.split(":", 1)[1] if x[:1] == "R" and x[1:2].isdigit() and ":" in x[:4] else x


def block_reasons(r):
    """-> sorted list of block reasons found anywhere in the record's reasons / rung verdicts."""
    xs = [_strip(x) for x in (r.get("reasons") or [])]
    for v in (r.get("rung_verdicts") or {}).values():
        if isinstance(v, dict) and not v.get("linked") and v.get("reason"): xs.append(str(v["reason"]))
    out = set()
    for x in xs:
        if ":blocked:" in ":" + x or x.startswith("blocked:") or x.startswith("audit:") or x in BLOCK_REASONS or x.split(":")[0] in BLOCK_REASONS: out.add(x)
    return sorted(out)


def has_block(r): return bool(block_reasons(r))
