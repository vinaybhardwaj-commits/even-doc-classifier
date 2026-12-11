"""Calibration: given resolver output and a labelled file (file -> true KX UHID or 'different'), compute precision /
recall per rung and suggest T_link / T_margin reaching precision >= target on the scored (R2) rung.
Labels: JSONL rows {file, label} where label is a UHID, "UHID#individual_id" (needed when mother and baby share a UHID),
or the literal "different" (belongs to no registry patient). A plain-UHID label never confirms a link on a shared UHID."""
import json

DIFFERENT = "different"


def is_correct(label, uhid, individual_id, shared_uhid=False):
    """label 'U#i' compares both; a plain UHID compares the UHID only, and is not enough when the UHID is shared."""
    if not label or label == DIFFERENT or uhid is None: return False
    if "#" in label: return label == f"{uhid}#{individual_id}"
    return label == uhid and not shared_uhid


def load_labels(path):
    out = {}
    for l in open(path):
        if l.strip():
            j = json.loads(l); out[j["file"]] = j["label"]
    return out


def per_rung(records, labels):
    stats = {}
    n_true = sum(1 for r in records if r["file"] in labels and labels[r["file"]] != DIFFERENT)
    for r in records:
        if r["file"] not in labels: continue
        s = stats.setdefault(r["rung"], {"linked": 0, "correct": 0})
        if r["status"] == "linked":
            shared = bool((r.get("rung_verdicts", {}).get("R2") or {}).get("shared_uhid"))
            s["linked"] += 1; s["correct"] += is_correct(labels[r["file"]], r["patient_uhid"], r.get("individual_id"), shared)
    for s in stats.values():
        s["precision"] = round(s["correct"] / s["linked"], 4) if s["linked"] else None
        s["recall"] = round(s["correct"] / n_true, 4) if n_true else None
    return stats


def suggest(records, labels, precision=0.995, t_links=None, t_margins=None):
    """Re-apply the R2 gates (anchor, name) at each (T_link, T_margin) over files that reached R2 and have a label.
    -> {T_link, T_margin, precision, recall, linked, n} for the best recall at precision >= target (None if none)."""
    rows = []
    for r in records:
        v = (r.get("rung_verdicts") or {}).get("R2")
        if not v or r["file"] not in labels or v.get("top_uhid") is None: continue
        if v.get("reason") in ("mixed_identity",) or str(v.get("reason", "")).startswith("blocked"): continue
        if not (v["anchor"] and v["name_ok"]): continue
        if v.get("confusable_only") and not v.get("date_ok"): continue      # R2 refuses these whatever the thresholds
        rows.append((v["score"], v["margin"], is_correct(labels[r["file"]], v["top_uhid"], v.get("top_individual"), v.get("shared_uhid", False))))
    n_true = sum(1 for r in records if r["file"] in labels and labels[r["file"]] != DIFFERENT)
    t_links = t_links or [x / 2 for x in range(10, 61)]
    t_margins = t_margins or [x / 2 for x in range(0, 31)]
    best = None
    for tl in t_links:
        for tm in t_margins:
            sel = [ok for s, m, ok in rows if s >= tl and m >= tm]
            if not sel: continue
            p = sum(sel) / len(sel)
            if p >= precision:
                rec = sum(sel) / n_true if n_true else 0.0
                cand = {"T_link": tl, "T_margin": tm, "precision": round(p, 4), "recall": round(rec, 4), "linked": len(sel), "n": len(rows)}
                if best is None or (cand["recall"], tl, tm) > (best["recall"], best["T_link"], best["T_margin"]): best = cand
    return best
