"""PATH B for EHBR: folder-number anchor, page-verified. Independent of the resolver ladder (PATH A); run both and compare.

python -m classifier.resolver.folder_anchor --files files.jsonl --identity identity.jsonl --registry reg_ehbr.csv
                                            [--results-a results.jsonl] --out-dir DIR

A case folder is named by the patient's AH number. Canonicalise it; when it is in the registry the folder names the candidate
individual and every file is VERIFIED against the pages (nothing links on the folder name alone):
  (a) a page patient name agrees with the registry name (identity.normalize.name_agrees: >=2 tokens, or both single-token;
      relationship-marker names (B/O W/O S/O D/O C/O guardian attender ...) never count),
  (b) no page shows a DIFFERENT registered UHID (anyone else's),
  (c) sex does not contradict; age at the DOCUMENT date within `b_age_tolerance` (3 y) of the dob when both are known.
Files with no usable name link only when >=1 other file of the folder linked by (a)-(c) and the existing folder-family
contradiction check (family.check) finds nothing.
A file present in two or more anchored folders links only to the one whose patient name matches the page; both/neither ->
unlinked `duplicate_ambiguous`. A folder whose AH number is not in the registry (`not_in_kx`) searches AH-series individuals by
page name + sex + age and links only a unique candidate with >=2 name tokens and age known and within tolerance (no phone is read).
Folders that are not AH-named are not PATH B's business: `folder_not_ah_named`.
Outputs: results_b.jsonl, results_ab.jsonl (A+B combined; A/B naming different patients -> unlinked `ab_disagree`), summary_ab.json."""
import argparse, json, os, re, sys
from collections import Counter, defaultdict
from ..identity import normalize as N
from ..identity import match as M
from ..run import folders as FO
from . import config as C, evidence as E, family as FM, score as S, names as NM, newborn as NB, uhid as U, contact as CT
from .registry import Registry

B_AGE_TOL = 3.0


def folder_ah(batch):
    """folder path -> canonical AH number or None (hint = last path segment)."""
    seg = (batch or "").replace("\\", "/").rstrip("/").split("/")[-1]
    for cand in (seg, FO.parse_folder_hint(seg)):
        u = N.normalize_uhid(cand) if cand else None
        if u and u.startswith("AH"): return u
    return None


def _cfg(cfg):
    c = dict(cfg or C.load_batch())
    c["dob_age_tolerance"] = B_AGE_TOL
    return c


def _names(ev):
    seen, out = set(), []
    for n in list(ev["names"]) + ([ev["name"]] if ev["name"] else []):
        if n and n not in seen: seen.add(n); out.append(n)
    return out


_DOCTOR = re.compile(r"(?<![a-z])(?:dr|doctor)(?![a-z])", re.I)


def _token_overlap(name, ind): return NM.share_token(name, ind["names"])


def _clearly_another_person(p, ind, own_ips, ev, cfg):
    """A disagreeing page name is clearly ANOTHER PERSON when it shares no name token with the patient (phonetic/OCR variants counted as
    shared) AND the page carries its own identity evidence: a different UHID or IP number, an age differing by > 3 y, or the opposite sex."""
    if _token_overlap(p.get("patient_name"), ind): return False
    u = N.normalize_uhid(p.get("uhid"))
    if u and u not in ind["uhids"] and not any(U.equivalent(u, x, 2) for x in ind["uhids"]): return True
    ip = N.normalize_ip(p.get("ip_number"))
    if ip and own_ips and ip not in own_ips: return True
    age, sex = N.parse_age_sex(p.get("age_sex"))
    if sex and ind["gender"] in ("M", "F") and sex != ind["gender"]: return True
    if age is not None:
        d = N.parse_date(p.get("document_date"))
        ok, _ = S.age_check({"age": age, "dates": [d] if d else list(ev["dates"])}, ind, cfg)
        if ok is False: return True
    return False


def verify(ev, ind, reg, cfg):
    """-> {name: agree|disagree|rel_only|none, why, contra: reason|None}. Page-vs-individual checks, EVERY page (not page 1 only):
      names  every patient name (not a relationship-marker name, not a doctor) must agree with the registry name; one that does
             not BLOCKS this path's own link: `page_name_other_person` when that page is clearly ANOTHER PERSON (see
             _clearly_another_person: a refusal), `page_name_disagrees` for spelling/OCR variance or partial overlap (a "cannot
             tell"), `name_disagrees` when no page name agrees; at least one must agree (a);
      (b)    no page prints a different registered UHID;
      (c)    sex of every page that has one, and age of every page that has one at that page's document date (+-3 y)."""
    agree = False
    disagreeing, own_ips = [], set()
    names_seen = False
    contra = None
    nb = NB.pages(ev, ind, cfg)            # the mother's newborn pages (clinical ruling): not a different patient
    for i, p in enumerate(ev["pages"]):
        if ev["page_issuer"].get(i) != "even":
            # not exempt from the identity veto: another person's outside report (no shared name token AND age > 3 y off or sex differs)
            n = p.get("patient_name")
            if N.name_tokens(n) and not N.has_relationship(n) and not _DOCTOR.search(str(n)) and not _token_overlap(n, ind):
                age, sex = N.parse_age_sex(p.get("age_sex"))
                if sex and ind["gender"] in ("M", "F") and sex != ind["gender"]: contra = contra or "outside_page_other_person"
                elif age is not None:
                    d = N.parse_date(p.get("document_date"))
                    ok, _ = S.age_check({"age": age, "dates": [d] if d else list(ev["dates"])}, ind, cfg)
                    if ok is False: contra = contra or "outside_page_other_person"
            continue
        if i in nb: continue
        n = p.get("patient_name")
        if N.name_tokens(n):
            names_seen = True
            if not N.has_relationship(n) and not _DOCTOR.search(str(n)):
                if any(N.name_agrees(n, rn) for rn in ind["names"]):
                    agree = True
                    ip = N.normalize_ip(p.get("ip_number"))
                    if ip: own_ips.add(ip)
                else: disagreeing.append(p)
        u = FM.read_uhid(p.get("uhid"), reg)
        if u and u in reg.known_uhids and u not in ind["uhids"]: contra = contra or "other_registered_uhid"
        age, sex = N.parse_age_sex(p.get("age_sex"))
        if sex and ind["gender"] in ("M", "F") and sex != ind["gender"]: contra = contra or "sex_contradiction"
        if age is not None:
            d = N.parse_date(p.get("document_date"))
            ok, _ = S.age_check({"age": age, "dates": [d] if d else list(ev["dates"])}, ind, cfg)
            if ok is False: contra = contra or "age_contradiction"
    contra = contra or CT.veto(ev, ind, reg)           # a DOB / mobile that is another registered person's, with their name
    own_ips |= {v["ip"] for v in ind["visits"] if v["ip"]}
    if disagreeing:
        other = any(_clearly_another_person(p, ind, own_ips, ev, cfg) for p in disagreeing)
        nm, why = "disagree", ("name_disagrees" if not agree else "page_name_other_person" if other else "page_name_disagrees")
    elif agree: nm, why = "agree", ""
    else: nm, why = ("rel_only" if names_seen else "none"), ""
    return {"name": nm, "why": why, "contra": contra, "newborn": bool(nb)}


def _rec(f, status, reason="", ind=None, rung="", flags=()):
    return {"file": f["file"], "sha256": f.get("sha256"), "path": "B", "status": status, "rung": rung if status == "linked" else "B6",
            "patient_uhid": ind["kx_uhid"] if ind and status == "linked" else None,
            "individual_id": ind["individual_id"] if ind and status == "linked" else None,
            "reasons": [] if status == "linked" else [reason], "flags": sorted(flags)}


def _link_by_page_uhid(ev, reg, cfg):
    """AH folder number absent from the registry. NO name search. The file links only when a page prints a DIFFERENT registered
    UHID (the folder's own number is unregistered) and the registry individual that owns it agrees on name (>= 2 tokens), sex and
    age (every page), with every registered UHID on every page belonging to that one individual. -> ind | "not_in_kx" """
    owners = set()
    for p in ev["pages"]:
        u = N.normalize_uhid(p.get("uhid"))
        if u and u in reg.by_uhid: owners |= set(reg.by_uhid[u])
    owners |= CT.candidates(ev, reg)                  # page DOB / own mobile + a shared name token (contact.py)
    if len(owners) != 1: return "not_in_kx"
    ind = reg.inds[next(iter(owners))]
    if not S.is_ah(ind): return "not_in_kx"
    v = verify(ev, ind, reg, cfg)
    if v["contra"] or v["name"] != "agree": return "not_in_kx"
    if not any(len([t for t in N.name_tokens(n) if len(t) > 1]) >= 2 and N.name_agrees(n, rn) for n in _names(ev) for rn in ind["names"]): return "not_in_kx"
    ok, _ = S.age_check(ev, ind, cfg)
    return ind if ok is True else "not_in_kx"


def link_b(files, ids, reg, cfg=None):
    """files: [{file, sha256, batch}], ids: sha -> identity row. -> list of PATH B records (same order as files)."""
    cfg = _cfg(cfg)
    evs = {}
    def ev_of(f):
        if f["sha256"] not in evs:
            row = ids.get(f["sha256"])
            evs[f["sha256"]] = E.build(row, cfg["unknown_issuer_is_even"]) if row else None
        return evs[f["sha256"]]
    anchor = {}                                   # folder -> individual | "ambiguous" | "not_in_kx" | None (not AH)
    for f in files:
        b = f["batch"]
        if b in anchor: continue
        u = folder_ah(b)
        if not u: anchor[b] = None
        else:
            iids = reg.by_uhid.get(u, [])
            anchor[b] = reg.inds[iids[0]] if len(iids) == 1 else ("ambiguous" if iids else "not_in_kx")
    # duplicate files across anchored folders
    where = defaultdict(set)
    for f in files:
        if isinstance(anchor[f["batch"]], dict): where[f["sha256"]].add(f["batch"])
    dup = {s: bs for s, bs in where.items() if len(bs) > 1}
    # pass 1: verified decisions
    st = {}
    for f in files:
        a, ev = anchor[f["batch"]], ev_of(f)
        if a is None: st[f["file"]] = ("unlinked", "folder_not_ah_named", None); continue
        if a == "ambiguous": st[f["file"]] = ("unlinked", "folder_uhid_ambiguous", None); continue
        if ev is None: st[f["file"]] = ("unlinked", "no_identity_row", None); continue
        if a == "not_in_kx":
            r = _link_by_page_uhid(ev, reg, cfg)
            st[f["file"]] = ("linked", "", r) if isinstance(r, dict) else ("unlinked", r, None)
            continue
        v = verify(ev, a, reg, cfg)
        if v["contra"]: st[f["file"]] = ("unlinked", v["contra"], None)
        elif v["name"] == "agree": st[f["file"]] = ("linked", "", a)
        elif v["name"] == "disagree": st[f["file"]] = ("unlinked", v["why"], None)
        else: st[f["file"]] = ("pending", v["name"], a)
    # duplicates: link only to the one anchored folder whose name matches the page
    for s, bs in dup.items():
        good = [f for f in files if f["sha256"] == s and f["batch"] in bs and st[f["file"]][0] == "linked"]
        gb = {f["batch"] for f in good}
        for f in files:
            if f["sha256"] == s and f["batch"] in bs:
                if len(gb) != 1: st[f["file"]] = ("unlinked", "duplicate_ambiguous", None)
    # pass 2: nameless files join a folder that has a name-verified file
    by_b = defaultdict(list)
    for f in files: by_b[f["batch"]].append(f)
    out = []
    for b, fs in by_b.items():
        a = anchor[b]
        if not isinstance(a, dict): continue
        linked = [x for x in fs if st[x["file"]][0] == "linked"]
        dates = [d for x in linked for d in (ev_of(x)["dates"] if ev_of(x) else [])]
        for f in fs:
            if st[f["file"]][0] != "pending": continue
            ev = ev_of(f)
            if not linked: st[f["file"]] = ("unlinked", "nameless_no_verified_sibling", None); continue
            bad = FM.check({"ev": ev, "row": ids[f["sha256"]]}, a, reg, dates, cfg)
            st[f["file"]] = ("unlinked", bad, None) if bad else ("linked", "", a)
    recs = []
    for f in files:
        s, reason, ind = st[f["file"]]
        flags = []
        if s == "linked" and isinstance(anchor[f["batch"]], dict):
            ev = ev_of(f); v = verify(ev, ind, reg, cfg)
            rung = "B-name" if v["name"] == "agree" else "B-folder"
            if v["newborn"]: flags.append("newborn_in_mother_chart")
        elif s == "linked": rung, flags = "B-page-uhid", ["not_in_kx_page_uhid"]
        else: rung = ""
        recs.append(_rec(f, s, reason, ind, rung, flags))
    return recs


# A link that B REFUSES for one of these is a conflict between two independent paths: the file is unlinked. (Reasons B gives for
# "cannot tell" - not_in_kx, nameless_*, duplicate_*, no_identity_row, folder_not_ah_named - are not a refusal and leave A's link alone.)
B_CONTRADICTIONS = {"age_contradiction", "sex_contradiction", "other_registered_uhid", "name_disagrees", "different_uhid_on_page", "page_name_other_person", "outside_page_other_person",
                   "contact_other_person_mobile", "contact_other_person_dob"}


def combine(recs_a, recs_b):
    """A (ladder results) + B -> final records. Both link the same individual: linked (both). Different individuals: unlinked
    `ab_disagree` (listed). One path only: linked with its path flag."""
    A = {r["file"]: r for r in recs_a}
    out, cnt = [], Counter()
    for b in recs_b:
        a = A.get(b["file"])
        al, bl = bool(a and a["status"] == "linked"), b["status"] == "linked"
        rec = dict(a) if a else {"file": b["file"], "status": "unresolved"}
        rec["sha256"] = b.get("sha256")
        if al and bl:
            if a["individual_id"] == b["individual_id"]: rec["paths"] = "A+B"; cnt["both_agree"] += 1
            else:
                rec.update(status="unresolved", patient_uhid=None, individual_id=None, paths="A!=B", reasons=["ab_disagree"], rung="AB6")
                rec["a_individual"], rec["b_individual"] = a["individual_id"], b["individual_id"]; cnt["disagree"] += 1
        elif al and b["status"] != "linked" and (b.get("reasons") or [""])[0] in B_CONTRADICTIONS:
            rec.update(status="unresolved", patient_uhid=None, individual_id=None, paths="A!B-refused", rung="AB6",
                       reasons=["a_b_conflict"], b_refusal=b["reasons"][0], a_individual=a["individual_id"])
            cnt["a_dropped_b_contradiction"] += 1
        elif al: rec["paths"] = "A"; cnt["a_only"] += 1
        elif bl and a and ("mixed_pages" in a.get("flags", []) or any("mixed_identity" in str(x) for x in a.get("reasons") or [])):
            rec.update(status="unresolved", patient_uhid=None, individual_id=None, paths="B!A-mixed", rung="AB6",
                       reasons=["b_link_refused_a_mixed_identity"]); cnt["b_refused_a_mixed"] += 1
        elif bl:
            rec.update(status="linked", patient_uhid=b["patient_uhid"], individual_id=b["individual_id"], rung=b["rung"], paths="B",
                       admission_ip=None, admission_match_by="pre_kx_altius", reasons=[])
            rec["flags"] = sorted(set((a or {}).get("flags", [])) | set(b["flags"]) | {"linked_by_path_b_only"}); cnt["b_only"] += 1
        else: rec["paths"] = "none"; cnt["neither"] += 1
        out.append(rec)
    return out, dict(cnt)


def propagate_twins(final, files):
    """Byte-identical copies (same sha256) whose every path sits under the SAME top-level AH folder share one identity read, so one
    copy's link is given to the unlinked copies. Never across folders, and never when the linked copies name different patients
    or a copy is an `ab_disagree`. -> (records, count propagated)"""
    by = defaultdict(list)
    for f in files: by[f["sha256"]].append(f["file"])
    top = {f["file"]: f["batch"] for f in files}
    R = {r["file"]: r for r in final}
    n = 0
    for sha, fs in by.items():
        if len(fs) < 2 or len({top[x] for x in fs}) != 1: continue
        linked = [R[x] for x in fs if R[x]["status"] == "linked"]
        if not linked or len({r["individual_id"] for r in linked}) != 1: continue
        if any((R[x].get("reasons") or [""])[0] == "ab_disagree" for x in fs): continue
        src = linked[0]
        for x in fs:
            if R[x]["status"] != "linked":
                R[x].update(status="linked", patient_uhid=src["patient_uhid"], individual_id=src["individual_id"], rung="TWIN", reasons=[],
                            admission_match_by=src.get("admission_match_by"), paths=R[x].get("paths", "none") + "+twin")
                R[x]["flags"] = sorted(set(R[x].get("flags", [])) | {"propagated_twin"}); n += 1
    return final, n


def expand_parts(files, ids, ov, npages):
    """A file a human split becomes one virtual file per part, each judged by Path B on its own pages (same part ranges as the ladder:
    review.decisions.part_ranges). B can then never file the whole file to one patient. -> files, ids, {part file: (sha256, part, split_of)}"""
    from ..review.decisions import part_ranges
    out, ids, parts = [], dict(ids), {}
    for f in files:
        sha, row = f["sha256"], ids.get(f["sha256"])
        cuts = ov.splits(sha) if ov else []
        if not cuts: out.append(f); continue
        pages = (row or {}).get("pages") or []
        for a, b in part_ranges([p.get("page", 1) for p in pages], npages.get(sha), cuts):
            part = f"p{a}-{b}"; key = f"{sha}#{part}"
            name = f"{f['file']}#{part}"
            out.append({**f, "file": name, "sha256": key})
            parts[name] = (sha, part, f["file"])
            if row is not None:
                r = {k: v for k, v in row.items() if a == 1 or k not in E.FIELDS}
                ids[key] = {**r, "sha256": key, "pages": [p for p in pages if a <= p.get("page", 1) <= b]}
    return out, ids, parts


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m classifier.resolver.folder_anchor")
    for k in ("files", "identity", "registry", "out-dir"): ap.add_argument("--" + k, required=True)
    ap.add_argument("--results-a"); ap.add_argument("--pages"); ap.add_argument("--hospital", help="only decisions made for this hospital apply")
    ap.add_argument("--decisions", help="human review decisions (dir or gs://...): applied to the combined result, link_method=human_review")
    ap.add_argument("--top-folder", action="store_true", help="batch = first path component of each file's rel/file path (EHBR: <AH folder>/<sub>/<file>)")
    a = ap.parse_args(argv)
    reg = Registry.from_files(a.registry)
    ids = {j["sha256"]: j for j in M._read_rows(a.identity) if "error" not in j}
    files = M._read_rows(a.files)
    if a.top_folder: files = [{**f, "batch": (f.get("rel") or f["file"]).replace("\\", "/").split("/")[0]} for f in files]
    ov = None
    if a.decisions:
        from ..review.store import load_decisions
        from ..review.decisions import Overrides
        ov = Overrides(load_decisions(a.decisions), a.hospital)
    npages = {}
    for p in (M._read_rows(a.pages) if a.pages else []): npages[p["sha256"]] = max(npages.get(p["sha256"], 0), p["page"])
    files, ids, parts = expand_parts(files, ids, ov, npages)
    recs_b = link_b(files, ids, reg)
    for r in recs_b:
        if r["file"] in parts: r["sha256"], r["part"], r["split_of"] = parts[r["file"]]
    os.makedirs(a.out_dir, exist_ok=True)
    w = lambda name, rows: open(os.path.join(a.out_dir, name), "w").write("".join(json.dumps(r, default=str) + "\n" for r in rows))
    w("results_b.jsonl", recs_b)
    summ = {"files": len(recs_b), "b_linked": sum(r["status"] == "linked" for r in recs_b),
            "b_linked_by_rung": dict(Counter(r["rung"] for r in recs_b if r["status"] == "linked")),
            "b_unlinked_reasons": dict(Counter(r["reasons"][0] for r in recs_b if r["status"] != "linked").most_common())}
    if a.results_a:
        recs_a = [json.loads(l) for l in open(a.results_a) if l.strip()]
        final, cnt = combine(recs_a, recs_b)
        final, ntwin = propagate_twins(final, files)
        cnt["propagated_twins"] = ntwin
        if ov:       # human decision beats both paths; a split file's parts are keyed sha256#part
            from ..review.apply import apply_human
            for r in final: apply_human(r, f"{r['sha256']}#{r['part']}" if r.get("part") else r.get("sha256"), ov, reg)
            cnt["human_decisions_applied"] = sum(r.get("link_method") == "human_review" for r in final)
        w("results_ab.jsonl", final)
        summ.update(a_linked=sum(r["status"] == "linked" for r in recs_a), overlap_counts=cnt,
                    final_linked=sum(r["status"] == "linked" for r in final))
    json.dump(summ, open(os.path.join(a.out_dir, "summary_ab.json"), "w"), indent=1)
    print(json.dumps(summ, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
