"""uhid_not_found rescue (EHBR). Applies to units whose FIRST reason is uhid_not_found; every other reason (a_b_conflict, mixed_identity,
name_mismatch, relationship_name, outside_record, audit / folder-only blocks ...) is a block and is never touched. Passes, in order:
  1 not_in_even_registry  the folder's Altius number is not in individuals (kx_uhid or old_kx_uhids): left unlinked, reason not_in_even_registry
  2 gap       the page UHID, normalised with the fixed canonical_ah (excess zeros, l/I/| separator, AH212 -> AH2122, KX-valid FY), IS in
              individuals (kx_uhid or old_kx_uhids): links when a page name agrees with the KX name and the strict audit is clean
  3 bare_seq  a bare handwritten sequence ('736', 'UHID-736') becomes AH<folder FY>/<seq> only when it equals the folder's UHID AND a sibling unit of
              the same folder is already linked to that patient; the strict audit (name / sex / age vetoes) still applies. Never on its own.
  4 not_uhid  the number is not a UHID (IP / admission / bill number, lab PID, FY only): the first reason becomes no_uhid so noreg can try the unit
  5 near      edit distance 1 from the folder UHID, a truncated sequence, or the right sequence with a wrong FY: links ONLY when an independent Opus
              page read says 'same' for the folder's patient AND a page name agrees with the KX name AND the audit is clean
A file is never linked to two people (a candidate must equal the file's existing individual) and a candidate that contradicts a linked sibling of
the folder's own patient is dropped."""
import re
from collections import Counter, defaultdict
from ..identity import normalize as N
from ..resolver import evidence as E, doclevel as DL
from . import noreg as NR
from .propagate import file_individuals
from .blocks import has_block

BLOCKS = {"a_b_conflict", "ab_disagree", "b_link_refused_a_mixed_identity", "mixed_identity", "name_mismatch", "relationship_name", "outside_record"}
FY_ONLY = re.compile(r"(?:AH)?(\d{2})(\d{2})")


def _top(f): return (f or "").replace("\\", "/").split("/")[0]


def _reasons(r): return [str(x).split(":", 1)[-1] if str(x)[:1] == "R" and ":" in str(x)[:4] else str(x) for x in (r.get("reasons") or [])]


def lev(a, b):
    p = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        c = [i]
        for j, cb in enumerate(b, 1): c.append(min(p[j] + 1, c[j - 1] + 1, p[j - 1] + (ca != cb)))
        p = c
    return p[-1]


class Index:
    """Every UHID an individual has (kx_uhid and old_kx_uhids), under its stored spelling and its normalised one."""
    def __init__(self, reg):
        self.by = defaultdict(set)
        for iid, ind in reg.inds.items():
            for u in ind["uhids"]:
                self.by[u.upper()].add(iid)
                n = N.normalize_uhid(u)
                if n: self.by[n].add(iid)

    def get(self, u): return self.by.get(u, set())


def _parts(u):
    """normalised UHID -> (fy or None, seq digits)."""
    m = re.fullmatch(r"AH(\d{4})/(\d+)", u or "")
    if m: return m.group(1), m.group(2)
    m = re.fullmatch(r"UHID-(\d+)", u or "")
    return (None, m.group(1)) if m else (None, None)


def _ip_numbers(row, ev):
    """Integers that appear as IP / admission numbers on the unit's pages (whole digit runs and the sequence of AH-style ones)."""
    out = set()
    for p in (row or {}).get("pages") or []:
        for run in re.findall(r"\d+", str(p.get("ip_number") or "")):
            if run.strip("0"): out.add(int(run))
    for ip in ev["ips"]:
        for run in re.findall(r"\d+", ip):
            if run.strip("0"): out.add(int(run))
    return out


def not_a_uhid(u, ipn, in_index):
    """True when the read number is evidently no UHID: FY only, an IP / admission number of the same pages, a 6-digit lab-style 00xxxx number."""
    if in_index: return False
    m = FY_ONLY.fullmatch(u.replace("UHID-", ""))
    if m and (int(m.group(2)) == (int(m.group(1)) + 1) % 100): return True
    fy, seq = _parts(u)
    if seq is None: return False
    if seq.strip("0") and int(seq) in ipn: return True
    return fy is None and len(seq) == 6 and seq.startswith("00")


def near_folder(u, fy_f, seq_f):
    """Read u vs the folder's own (fy, seq): -> kind or None. Only the three shapes the brief names."""
    fy, seq = _parts(u)
    if seq is None: return None
    s, f = seq.lstrip("0"), seq_f.lstrip("0")
    if not s or not f: return None
    if fy is not None and fy != fy_f and s == f: return "wrong_fy"
    if fy not in (None, fy_f): return None
    if s != f and len(s) >= 2 and f.endswith(s): return "truncated"
    if s != f and lev(s, f) == 1: return "ed1"
    return None


def _page_names(ev): return [n for n in ev["names"] if N.name_tokens(n) and not N.has_relationship(n)]


def _name_agrees(ev, ind):
    """A page name agrees with a KX name: exact token rule, or the v5 one-edit-per-token rule (one missing double letter in handwriting is tolerated)."""
    return any(N.name_agrees(n, rn) or N.name_agrees_v5(n, rn) for n in _page_names(ev) for rn in ind["names"])


SOFT_NAME_AUDIT = {"name_disagrees", "page_name_disagrees"}      # 'no page name agrees EXACTLY': replaced here by _name_agrees; the other-person verdicts stay


def run(recs, rows, reg, cfg, confirm=None):
    """-> (new records, counts). recs: results_docs rows; rows: unit_sha256 -> identity row; confirm: Opus page confirm (None = near matches stay unlinked)."""
    out = [dict(r) for r in recs]
    n = Counter()
    idx = Index(reg)
    ev_c = {}
    def evid(r):
        k = r["unit_sha256"]
        if k not in ev_c: ev_c[k] = E.build(rows.get(k) or {"pages": []}, cfg["unknown_issuer_is_even"])
        return ev_c[k]
    def folder(r):
        fn = N.normalize_uhid(_top(r["file"]))
        fy, seq = _parts(fn)
        return fn, fy, seq, (idx.get(fn) if fy else set())
    todo = [r for r in out if r["status"] != "linked" and DL.first_reason(r) == "uhid_not_found" and not has_block(r)]
    n["candidates"] = len(todo)
    # 1 folder not in individuals: do not try
    rest = []
    for r in todo:
        fn, fy, seq, fids = folder(r)
        if fy and not fids:
            r["reasons"] = ["not_in_even_registry"] + [x for x in (r.get("reasons") or [])[1:]]
            r["uhidfix"] = "not_in_even_registry"; n["not_in_even_registry"] += 1
        else: rest.append(r)
    def folder_linked():
        d = defaultdict(set)
        for r in out:
            if r["status"] == "linked" and r.get("individual_id"): d[_top(r["file"])].add(r["individual_id"])
        return d
    def try_link(r, iid, how, need_name, ev, ctx_confirm=None):
        """Common gates. -> True when r was linked to iid."""
        ind = reg.inds[iid]
        who = file_individuals(out).get(r["file"], set())
        if who and who != {iid}: r["uhidfix"] = how + ":file_has_other_person"; n["refused_two_people"] += 1; return False
        fl, (_, _, _, fids) = folder_linked()[_top(r["file"])], folder(r)
        if len(fids) == 1 and fids <= fl and iid not in fids: r["uhidfix"] = how + ":contradicts_folder"; n["refused_folder"] += 1; return False
        nm_ok = _name_agrees(ev, ind)
        if (need_name or _page_names(ev)) and not nm_ok: r["uhidfix"] = how + ":name_not_agreed"; n["refused_name"] += 1; return False
        src = {"individual_id": iid, "patient_uhid": ind["kx_uhid"], "rung": "UHIDFIX"}
        bad = [b for b in DL.audit(src, rows.get(r["unit_sha256"]) or {"pages": []}, reg, cfg, strict=True) if not (nm_ok and b in SOFT_NAME_AUDIT)]
        if bad: r["uhidfix"] = how + ":audit"; n["refused_audit"] += 1; n["audit_" + bad[0]] += 1; return False
        if ctx_confirm is not None:
            v = ctx_confirm(r, ind, ev)
            if not (v.get("verdict") == "same" and v.get("candidate") == ind["kx_uhid"]):
                r["uhidfix"] = "near:opus_" + str(v.get("verdict") or "cannot_tell"); n["near_opus_" + str(v.get("verdict") or "cannot_tell")] += 1; return False
        r.update(status="linked", individual_id=iid, patient_uhid=ind["kx_uhid"], rung="UHIDFIX", reasons=[])
        r["flags"] = sorted(set(r.get("flags", [])) | {"uhidfix_" + how}); r["uhidfix"] = "linked_" + how; n["linked_" + how] += 1
        return True
    # 2 gap, 3 bare_seq
    left = []
    for r in rest:
        ev = evid(r); us = sorted(set(ev["uhids"]))
        ids = [idx.get(u) for u in us]
        if us and all(len(i) == 1 for i in ids) and len({next(iter(i)) for i in ids}) == 1:
            try_link(r, next(iter(ids[0])), "gap", True, ev); continue
        left.append(r)
    rest, left = left, []
    for r in rest:
        ev = evid(r); us = sorted(set(ev["uhids"])); fn, fy, seq, fids = folder(r)
        if len(us) == 1 and fy and len(fids) == 1 and _parts(us[0])[0] is None and _parts(us[0])[1] and int(_parts(us[0])[1]) == int(seq):
            (iid,) = fids
            if iid in folder_linked()[_top(r["file"])]:
                try_link(r, iid, "bare_seq", False, ev); continue
            r["uhidfix"] = "bare_seq:no_linked_sibling"; n["bare_no_sibling"] += 1; continue
        left.append(r)
    # 4 not a UHID -> no_uhid; 5 near (Opus)
    for r in left:
        ev = evid(r); us = sorted(set(ev["uhids"])); fn, fy, seq, fids = folder(r)
        ipn = _ip_numbers(rows.get(r["unit_sha256"]), ev)
        if us and all(not_a_uhid(u, ipn, bool(idx.get(u))) for u in us):
            r["reasons"] = ["no_uhid"] + [x for x in (r.get("reasons") or [])[1:]]
            r["flags"] = sorted(set(r.get("flags", [])) | {"uhid_not_a_uhid"}); r["uhidfix"] = "not_a_uhid"; n["not_a_uhid"] += 1; continue
        kinds = {near_folder(u, fy, seq) for u in us} if fy and len(fids) == 1 else set()
        if len(us) == 1 and kinds and None not in kinds:
            (iid,) = fids
            if confirm is None:
                if _name_agrees(ev, reg.inds[iid]): r["uhidfix"] = "near:needs_confirm"; n["near_needs_confirm"] += 1
                else: r["uhidfix"] = "near:name_not_agreed"; n["refused_name"] += 1
                continue
            def ask(rr, ind, e):
                return confirm({"document_dates": [str(d) for d in e["dates"]]}, [NR.cand_dict(ind)], {"sha256": rr.get("unit_sha256") or rr.get("file"), "file": rr.get("file")})
            try_link(r, iid, "near", True, ev, ctx_confirm=ask)
            continue
        r["uhidfix"] = "unchanged"; n["unchanged"] += 1
    return out, dict(n)
