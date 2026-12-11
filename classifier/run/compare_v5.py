"""Compare our pages + resolve results against a reference (v5) sheet's 'Pages' sheet. Output has counts only."""
import collections, json, os
from .config import read_jsonl


def _ref_rows(xlsx):
    import openpyxl
    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    ws = wb["Pages"]
    it = ws.iter_rows(values_only=True)
    hdr = [str(h or "").strip().lower() for h in next(it)]
    def col(*names):
        for n in names:
            if n.lower() in hdr: return hdr.index(n.lower())
        return None
    ci = {k: col(*v) for k, v in {"fid": ("File id",), "page": ("Page",), "form": ("Form code",), "uhid": ("UHID",), "status": ("Link status",),
                                  "why": ("Why unlinked",), "dec": ("Decided by",)}.items()}
    g = lambda r, k: ("" if ci[k] is None or r[ci[k]] is None else str(r[ci[k]]).strip())
    out = {}
    for r in it:
        if not r or r[ci["fid"]] is None: continue
        try: pg = int(r[ci["page"]])
        except (TypeError, ValueError): continue
        out[(g(r, "fid"), pg)] = {"form": g(r, "form"), "uhid": g(r, "uhid"), "linked": g(r, "status").lower() == "linked", "why": g(r, "why"), "dec": g(r, "dec")}
    return out


def _paths(x):
    if isinstance(x, dict): return x
    return {"pages": x.pages_jsonl, "files": x.files_jsonl, "results": x.p("resolve", "results.jsonl"), "out_dir": x.p("report")}


def compare_with_sheet(ctx_or_paths, sheet_xlsx_v5):
    P = _paths(ctx_or_paths)
    ref = _ref_rows(sheet_xlsx_v5)
    files = {f.get("file"): f.get("sha256") for f in read_jsonl(P["files"])}
    res = {}
    for r in read_jsonl(P["results"]):
        sha = files.get(r.get("file"), r.get("file"))
        res[sha] = {"linked": r.get("status") == "linked", "uhid": r.get("patient_uhid") or ""}
    ours = {(p["sha256"][:16], int(p["page"]) + 1): p for p in read_jsonl(P["pages"])}
    full = {p["sha256"][:16]: p["sha256"] for p in ours.values()}
    matched = [k for k in ref if k in ours]
    cls_ok, why = 0, collections.Counter()
    both_linked = uhid_eq = ref_only = ours_only = 0
    for k in matched:
        r, o = ref[k], ours[k]
        if (r["form"] or "") == (o.get("form_code") or ""): cls_ok += 1
        else: why["class_diff:" + ("ref_unlabelled" if not r["form"] else "ours_unlabelled" if not o.get("form_code") else "different_form")] += 1
        l = res.get(full.get(k[0]))
        ol, ou = (l["linked"], l["uhid"]) if l else (False, "")
        if r["linked"] and ol:
            both_linked += 1
            if r["uhid"] == ou: uhid_eq += 1
            else: why["link_diff:uhid_differs"] += 1
        elif r["linked"]: ref_only += 1; why["link_diff:ours_unlinked" + (":no_result" if l is None else "")] += 1
        elif ol: ours_only += 1; why["link_diff:ref_unlinked" + (":" + r["why"][:40] if r["why"] else "")] += 1
    n = len(matched)
    out = {"reference_pages": len(ref), "our_pages": len(ours), "matched_pages": n, "only_in_reference": len(ref) - n,
           "classification_agreement_pct": round(100.0 * cls_ok / n, 2) if n else 0.0,
           "linking": {"both_linked": both_linked, "uhid_equal": uhid_eq, "agreement_pct": round(100.0 * uhid_eq / both_linked, 2) if both_linked else 0.0,
                       "linked_in_ref_only": ref_only, "linked_in_ours_only": ours_only},
           "differences_by_reason": dict(why.most_common())}
    d = P["out_dir"]; os.makedirs(d, exist_ok=True)
    json.dump(out, open(os.path.join(d, "compare_v5.json"), "w"), indent=1)
    md = ["# Comparison with v5 sheet", "", f"Matched pages: {n} of {len(ref)} reference, {len(ours)} ours",
          f"Classification agreement: {out['classification_agreement_pct']}%",
          f"Linking agreement (both linked): {out['linking']['agreement_pct']}% of {both_linked}; linked only in reference {ref_only}; only in ours {ours_only}", "",
          "## Differences by reason", ""] + [f"- {k}: {v}" for k, v in out["differences_by_reason"].items()]
    open(os.path.join(d, "compare_v5.md"), "w").write("\n".join(md) + "\n")
    return out
