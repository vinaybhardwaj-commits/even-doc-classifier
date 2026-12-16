"""In-file / in-admission propagation (EHBR). A document left unlinked for want of evidence of its own (no readable UHID / name) takes the
patient of its file's linked documents when ONE of these ties it to the same admission, and nothing on its pages disagrees:
  ip     its page prints the same IP number as a linked document of that file (or of another file in the same folder: same admission paperwork)
  dates  every date on its pages falls inside the admission window (IP number + dates in the registry visits) of a linked document's patient
Blocks are kept: only reasons in PROPAGABLE are touched. A contradiction, page mix, relative / baby name, outside-institution or
other-patient-number reason is never a candidate. A file whose linked documents already name two people is skipped (never link a file to two people);
a document never takes a link that would give its file a second individual.
Records: results_docs.jsonl rows (file, unit_sha256, status, individual_id, patient_uhid, reasons, flags); rows: unit_sha256 -> identity row."""
from collections import defaultdict
from ..resolver import evidence as E, doclevel as DL
from .blocks import has_block

PROPAGABLE = {"no_uhid", "no_evidence", "nameless_no_verified_sibling"}


def _top(f): return (f or "").replace("\\", "/").split("/")[0]


def _window_hit(ind, ips, dates):
    """True when the document's IP number is one of the patient's IP visits, or all its dates fall inside one IP visit window."""
    ipv = [v for v in ind["visits"] if v["type"] == "IP"]
    if ips and any(v["ip"] in ips for v in ipv): return True
    if not dates: return False
    return any(v["start"] and all(v["start"] <= d <= (v["end"] or v["start"]) for d in dates) for v in ipv)


def file_individuals(recs):
    out = defaultdict(set)
    for r in recs:
        if r["status"] == "linked" and r.get("individual_id"): out[r["file"]].add(r["individual_id"])
    return out


def double_linked(recs):
    """Files whose documents are linked to more than one individual (must be 0 in a filed set)."""
    return {f: sorted(s) for f, s in file_individuals(recs).items() if len(s) > 1}


def propagate(recs, rows, reg, cfg):
    """-> (new records, Counter-like dict of counts). Records are copied; a linked document gets rung PROP, flag prop_ip | prop_window."""
    out, n = [dict(r) for r in recs], {"prop_ip": 0, "prop_window": 0, "skipped_two_people": 0, "skipped_audit": 0}
    by_file, by_folder_ip = defaultdict(list), defaultdict(set)
    ev = {}
    def evid(r):
        k = r["unit_sha256"]
        if k not in ev: ev[k] = E.build(rows.get(k) or {"pages": []}, cfg["unknown_issuer_is_even"])
        return ev[k]
    for r in out:
        by_file[r["file"]].append(r)
        if r["status"] == "linked":
            for ip in evid(r)["ips"]: by_folder_ip[(_top(r["file"]), ip)].add(r["individual_id"])
    for f, ds in by_file.items():
        who = {d["individual_id"] for d in ds if d["status"] == "linked"}
        if len(who) > 1: n["skipped_two_people"] += 1; continue
        for d in ds:
            if d["status"] == "linked" or DL.first_reason(d) not in PROPAGABLE or has_block(d): continue
            e = evid(d)
            cand, how = None, None
            if who:                                         # file already names exactly one patient
                (iid,) = who; ind = reg.inds[iid]
                file_ips = {ip for x in ds if x["status"] == "linked" for ip in evid(x)["ips"]}
                if e["ips"] and set(e["ips"]) & file_ips: cand, how = iid, "prop_ip"
                elif _window_hit(ind, set(e["ips"]), e["dates"]) and (e["ips"] or e["dates"]): cand, how = iid, "prop_window"
            elif e["ips"]:                                  # no linked document in this file: same IP number, same folder, one patient
                s = set().union(*(by_folder_ip.get((_top(f), ip), set()) for ip in e["ips"]))
                if len(s) == 1: (cand,) = s; how = "prop_ip"
            if not cand: continue
            src = {"individual_id": cand, "patient_uhid": reg.inds[cand]["kx_uhid"], "rung": "PROP"}
            if DL.audit(src, rows.get(d["unit_sha256"]) or {"pages": []}, reg, cfg, strict=True): n["skipped_audit"] += 1; continue
            d.update(status="linked", individual_id=cand, patient_uhid=reg.inds[cand]["kx_uhid"], rung="PROP", reasons=[])
            d["flags"] = sorted(set(d.get("flags", [])) | {how}); n[how] += 1
            who = {cand}
    return out, n
