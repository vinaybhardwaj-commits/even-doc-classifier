"""report stage: per-batch report (json + md). Counts only; no names or UHIDs."""
import collections, glob, hashlib, json, os
from .config import read_jsonl


def _jload(path, default=None):
    try: return json.load(open(path))
    except (OSError, ValueError): return default


def _pct(a, b): return round(100.0 * a / b, 1) if b else 0.0


def file_links(ctx):
    """-> (sha -> {status, rung, uhid, flags}, sha -> folder)"""
    files = read_jsonl(ctx.files_jsonl)
    by_file = {r.get("file"): r for r in read_jsonl(ctx.p("resolve", "results.jsonl"))}
    link, folder = {}, {}
    for f in files:
        sha = f.get("sha256")
        r = by_file.get(f.get("file")) or by_file.get(sha)
        rel = f.get("rel") or f.get("file") or ""
        folder[sha] = os.path.dirname(rel)
        if r: link[sha] = {"status": r.get("status"), "rung": r.get("rung"), "uhid": r.get("patient_uhid") if r.get("status") == "linked" else None, "flags": r.get("flags") or []}
    return link, folder


def mixed_folders(link, folder):
    by = collections.defaultdict(set)
    flagged = set()
    for sha, l in link.items():
        if l["uhid"]: by[folder.get(sha, "")].add(l["uhid"])
        if any("mixed" in str(x) for x in l["flags"]): flagged.add(folder.get(sha, ""))
    mixed = {f for f, u in by.items() if len(u) > 1} | flagged
    return [{"folder_id": hashlib.sha256(f.encode()).hexdigest()[:10], "uhids": len(by.get(f, ())), "flagged": f in flagged} for f in sorted(mixed)]


def vendor_scorecard(pages, link, pending_ids):
    byv = collections.defaultdict(lambda: {"files": set(), "linked": set(), "pages": 0, "unlabelled": 0, "pending": 0, "blank": 0})
    for p in pages:
        v = byv[p.get("vendor") or "unknown"]
        v["files"].add(p["sha256"]); v["pages"] += 1
        if p["sha256"] in link and link[p["sha256"]]["status"] == "linked": v["linked"].add(p["sha256"])
        if not p.get("form_code") or str(p.get("form_code")).upper() in ("UNKNOWN", "UNLABELLED"): v["unlabelled"] += 1
        if p.get("id") in pending_ids: v["pending"] += 1
        if p.get("blank"): v["blank"] += 1
    return {k: {"files": len(v["files"]), "pages": v["pages"], "linked_pct": _pct(len(v["linked"]), len(v["files"])),
                "unlabelled_pct": _pct(v["unlabelled"], v["pages"]), "pending_pct": _pct(v["pending"], v["pages"]), "blank_pct": _pct(v["blank"], v["pages"])}
            for k, v in sorted(byv.items())}


def costs(ctx):
    c = {}
    rs = _jload(ctx.read_summary, {}) or {}
    c["reads_usd"] = float(rs.get("cost_usd", rs.get("usd", rs.get("total_cost_usd", 0))) or 0)
    c["resolver_usd"] = float((_jload(ctx.p("resolve", "state", "cost.json"), {}) or {}).get("usd", 0) or 0)
    cls = 0.0
    for p in glob.glob(ctx.p("classify", "*report*.json")) + glob.glob(ctx.p("work", "*report*.json")):
        j = _jload(p, {}) or {}
        if isinstance(j, dict): cls += float(j.get("cost_usd", j.get("usd", 0)) or 0)
    c["classify_usd"] = cls
    c["identity_usd"] = float((((_jload(ctx.state, {}) or {}).get("identity") or {}).get("info") or {}).get("cost_usd", 0) or 0)
    c["total_usd"] = round(sum(c.values()), 4)
    return c


def _fid(x): return hashlib.sha256((x or "").encode()).hexdigest()[:10]


def dupes_section(ctx, files):
    fl = _jload(ctx.p("resolve", "folder_flags.json"), None) or {}
    pairs = fl.get("folder_pairs") or []
    byv = collections.Counter()
    for f in files:
        if f.get("duplicate_across_folders"):
            for b in (f.get("batches") or [f.get("vendor") or "unknown"]): byv[b or "unknown"] += 1
    return {"duplicate_files": sum(bool(f.get("duplicate_across_folders")) for f in files),
            "extra_paths": sum(max(len(f.get("paths") or [1]) - 1, 0) for f in files),
            "same_file_under_two_case_folders": [[_fid(a), _fid(b)] for a, b in pairs],
            "by_vendor": dict(sorted(byv.items())),
            "misfiled_copies": [{"sha256": m["sha256"][:12], "folder_id": _fid(m["folder"])} for m in fl.get("misfiled_copies") or []],
            "folder_hint": fl.get("hint") or {}}


def build(ctx):
    pages = read_jsonl(ctx.pages_jsonl)
    files = read_jsonl(ctx.files_jsonl)
    link, folder = file_links(ctx)
    pending = {r.get("id") for r in read_jsonl(ctx.read_pending)}
    nov = _jload(ctx.novelty_report, {}) or {}
    card = _jload(ctx.p("resolve", "results.jsonl.scorecard.json"), None)
    rungs = collections.Counter(l["rung"] for l in link.values() if l["status"] == "linked")
    st = collections.Counter(l["status"] for l in link.values())
    rep = {"hospital": ctx.hospital,
           "counts": {"files": len(files), "pages": len(pages), "blank": sum(bool(p.get("blank")) for p in pages),
                      "by_form": dict(collections.Counter(p.get("form_code") or "UNLABELLED" for p in pages).most_common()),
                      "by_decided_by": dict(collections.Counter(p.get("decided_by") or "none" for p in pages))},
           "unknown_titles": nov.get("unknown_titles", nov.get("unknown", nov)) if isinstance(nov, dict) else nov,
           "mixed_folders": mixed_folders(link, folder),
           "vendors": vendor_scorecard(pages, link, pending),
           "read_coverage": _jload(ctx.read_summary, None), "read_pending_pages": len(pending),
           "link": {"profile": (_jload(ctx.p("resolve", "progress.json"), {}) or {}).get("profile"), "status": dict(st), "no_result": len(files) - len(link), "rungs": dict(rungs), "scorecard": card},
           "cost": costs(ctx)}
    rep["duplicates"] = dupes_section(ctx, files)
    for k, n in rep["duplicates"]["by_vendor"].items():
        if k in rep["vendors"]: rep["vendors"][k]["same_file_under_two_case_folders"] = n
    try:
        from . import catalogue_learn
        if hasattr(catalogue_learn, "report_section"): rep["catalogue"] = catalogue_learn.report_section(ctx)
    except ImportError: pass
    return rep


def _table(d, head):
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(str(x) for x in r) + " |" for r in d]


def render_md(rep):
    c = rep["counts"]
    L = [f"# Batch report: {rep['hospital']}", "", f"Files {c['files']}, pages {c['pages']}, blank {c['blank']}", "", "## Pages by form", ""]
    L += _table(list(c["by_form"].items()), ["form", "pages"]) + ["", "## Decided by", ""] + _table(list(c["by_decided_by"].items()), ["decided_by", "pages"])
    L += ["", "## Vendors", ""] + _table([(k, v["files"], v["pages"], v["linked_pct"], v["unlabelled_pct"], v["pending_pct"], v["blank_pct"]) for k, v in rep["vendors"].items()],
                                       ["vendor", "files", "pages", "linked %", "unlabelled %", "pending %", "blank %"])
    d = rep.get("duplicates") or {}
    h = d.get("folder_hint") or {}
    L += ["", "## Duplicate copies", "", f"Files under more than one folder/batch: {d.get('duplicate_files', 0)}; extra paths: {d.get('extra_paths', 0)}",
          f"Same file filed under two case folders: {len(d.get('same_file_under_two_case_folders', []))} folder pairs"]
    L += [f"- {a} / {b}" for a, b in d.get("same_file_under_two_case_folders", [])]
    L += ["", f"## Misfiled copies: {len(d.get('misfiled_copies', []))}", ""] + [f"- file {m['sha256']} in folder {m['folder_id']}" for m in d.get("misfiled_copies", [])]
    L += ["", "## Folder hints", "", f"Agree {h.get('agree', 0)}, disagree {h.get('disagree', 0)}, hint but unlinked {h.get('unlinked_with_hint', 0)}, disagreement rate {h.get('disagree_rate', 0.0)}"]
    if rep.get("catalogue"): L += ["", "## Catalogue", "", f"{rep['catalogue']}"]
    L += ["", "## Linking", "", f"Status: {rep['link']['status']}; no resolver result: {rep['link']['no_result']}", f"Rungs: {rep['link']['rungs']}", f"Resolver profile: {rep['link'].get('profile')}",
          "", f"## Mixed folders: {len(rep['mixed_folders'])}", ""]
    ut = rep["unknown_titles"]
    L += [f"## Unknown titles: {len(ut) if hasattr(ut, '__len__') else ut}", "", f"## Read coverage", "", f"Pending pages: {rep['read_pending_pages']}", f"Summary: {rep['read_coverage']}",
          "", "## Cost (USD)", ""] + _table(list(rep["cost"].items()), ["item", "usd"])
    return "\n".join(L) + "\n"


def run(ctx):
    rep = build(ctx)
    os.makedirs(os.path.dirname(os.path.abspath(ctx.report_json)), exist_ok=True)
    json.dump(rep, open(ctx.report_json, "w"), indent=1, default=str)
    open(ctx.report_md, "w").write(render_md(rep))
    info = {"files": rep["counts"]["files"], "pages": rep["counts"]["pages"], "mixed_folders": len(rep["mixed_folders"]), "total_usd": rep["cost"]["total_usd"]}
    if ctx.p("report", "reference_v5.xlsx") and os.path.exists(ctx.p("report", "reference_v5.xlsx")):
        from .compare_v5 import compare_with_sheet
        info["compare_v5"] = compare_with_sheet(ctx, ctx.p("report", "reference_v5.xlsx")).get("classification_agreement_pct")
    return info
