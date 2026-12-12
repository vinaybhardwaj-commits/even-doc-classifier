"""Patient sheet (xlsx): Pages / Patients / Unlinked / Method. One row per page; a page takes its file's link.
Inputs are the resolver output (run / run-batch), the file list, page form labels and the identity rows.
  files.jsonl rows : {file, sha256, batch, rel?, source?}
  pages.jsonl rows : {sha256, page, form_code, form_name?, family?, pulse_class?, decided_by?, blank?}   (one per page)"""
import collections
from ..identity import normalize as N

BASIS = {"R1": "page identity (UHID + name + admission)", "R2": "page identity (scored)", "R3": "page re-read (issuer-aware)",
         "R4+R5": "adjudicated (Opus + Gemini)", "FAMILY": "folder family", "RESTORE": "restored (v5 drop-audit rule)"}
OTHER_EVEN = ("indiranagar", "hsr", "whitefield", "ehin", "ehbr", "brookefield")
PAGES_HDR = ["Hospital", "UHID", "Link status", "Linked by", "Why unlinked", "Patient name (registry if linked)", "Name as read on page 1", "Age/sex",
             "IP number", "Document date", "Source", "Drive path", "File id", "Page", "Form code", "Form name", "Family", "Pulse class", "Decided by",
             "Blank", "Admission (IP no.)", "Admitted", "Discharged", "Admission matched by", "Flags"]
DOC_HDR = ["Document pages", "Document link", "Document UHID", "File link status", "Soft flags"]      # appended when the sheet is built from doclevel results


def hospital_label(h, has_uhid):
    s = (h or "").lower()
    if "even" in s:
        return h.strip() if any(k in s for k in OTHER_EVEN) else "Even Hospital, Race Course Road"
    if not s.strip(): return "Even Hospital, Race Course Road (inferred from UHID)" if has_uhid else "Unknown"
    return h.strip()


def _visit(ind, ip):
    for v in (ind or {}).get("visits", []):
        if v["ip"] and v["ip"] == ip: return v
    return None


def doc_counts(docs):
    """doclevel results_docs rows -> {files, files_linked, files_partial, documents, documents_linked}. A file is linked when every one of
    its documents is linked to one patient, partial when only some are."""
    by = collections.defaultdict(list)
    for d in docs: by[d["file"]].append(d)
    full = sum(all(x["status"] == "linked" for x in ds) and len({x["individual_id"] for x in ds}) == 1 for ds in by.values())
    part = sum(any(x["status"] == "linked" for x in ds) for ds in by.values()) - full
    return {"files": len(by), "files_linked": full, "files_partial": part, "documents": len(docs), "documents_linked": sum(d["status"] == "linked" for d in docs)}


def _doc_for(docs_of_file, page):
    """the document record whose page range holds `page` (1-based); a record without a range is the whole file."""
    for d in docs_of_file or ():
        rg = d.get("doc") or {}
        if rg.get("start") is None or rg["start"] <= page <= rg["end"]: return d
    return None


def rows_for(results, files, pages, idrows, reg, docs=None):
    """-> list of row lists (PAGES_HDR order) and a stats Counter. docs (doclevel results_docs rows): a page takes ITS DOCUMENT's link
    (a page outside every document range, e.g. a skipped blank document, takes no link); without docs a page takes its file's link."""
    res = {r["file"]: r for r in results}
    doc_by = collections.defaultdict(list)
    for d in docs or (): doc_by[d["file"]].append(d)
    byfile = {}
    for f in files:
        byfile[f.get("sha256") or f["file"]] = f
    pg_by = collections.defaultdict(list)
    for p in pages: pg_by[p["sha256"]].append(p)
    rows, stat = [], collections.Counter()
    fstat = {}
    for fn, ds in doc_by.items():
        nl = sum(d["status"] == "linked" for d in ds)
        fstat[fn] = "linked" if nl == len(ds) and len({d["individual_id"] for d in ds}) == 1 else ("partial" if nl else "unlinked")
    for sha, plist in pg_by.items():
        f = byfile.get(sha) or {"file": sha}
        r = res.get(f["file"])
        idr = idrows.get(sha) or {}
        first = (idr.get("pages") or [idr or {}])[0] if idr else {}
        for p in sorted(plist, key=lambda x: x["page"]):
            if docs is not None and f["file"] in doc_by: r = _doc_for(doc_by[f["file"]], p["page"] + 1)      # pages.jsonl numbers pages from 0; document ranges are 1-based
            linked = bool(r and r["status"] == "linked")
            u = r["patient_uhid"] if linked else ""
            ind = reg.inds.get(r["individual_id"]) if linked else None
            name = (ind["names"][0] if ind and ind["names"] else "") if linked else (idr.get("patient_name") or first.get("patient_name") or "")
            why = "" if linked or not r else "; ".join(r.get("reasons") or [])
            if not r: why = "no_resolver_result"
            adm = _visit(ind, r.get("admission_ip")) if linked else None
            rows.append([hospital_label(idr.get("hospital") or first.get("hospital"), bool(u)), u or "", "linked" if linked else "unlinked",
                         BASIS.get(r["rung"], r["rung"]) if linked else "", why, name, first.get("patient_name") or idr.get("patient_name") or "",
                         first.get("age_sex") or idr.get("age_sex") or "", first.get("ip_number") or idr.get("ip_number") or "",
                         first.get("document_date") or idr.get("document_date") or "", f.get("source", ""), f.get("rel") or f["file"], sha[:16], p["page"],
                         p.get("form_code", ""), p.get("form_name", ""), p.get("family", ""), p.get("pulse_class", ""), p.get("decided_by", ""),
                         "blank" if p.get("blank") else "", (r.get("admission_ip") or "") if linked else "", str(adm["start"] or "") if adm else "",
                         str(adm["end"] or "") if adm else "", r.get("admission_match_by", "") if linked and r.get("admission_ip") else (r.get("admission_match_by", "") if linked else ""),
                         "; ".join(r.get("flags") or []) if r else ""] + ([
                (lambda g: f"{g['start']}-{g['end']}" if g.get("start") is not None else "whole file")((r or {}).get("doc") or {}),
                ("linked: " + (r.get("rung") or "") if linked else "unlinked") if r else "no document", u or "", fstat.get(f["file"], ""),
                "; ".join(r.get("soft_flags") or []) if r else ""] if docs is not None else []))
            stat["linked" if linked else "unlinked"] += 1
    rows.sort(key=lambda x: (x[0], x[1] or "~", x[5] or "~", x[20] or "~", x[9] or "", x[12], x[13]))
    return rows, stat


def method_notes(stat, rungs, n_files, n_pages, dc=None):
    return ([[f"Files: {dc['files_linked']} linked (every document linked to one patient), {dc['files_partial']} partly linked, {dc['files'] - dc['files_linked'] - dc['files_partial']} unlinked. "
              f"Documents: {dc['documents_linked']} linked of {dc['documents']}. A page takes its document's link."]] if dc else []) + [["Patient-link sheet built by classifier.resolver (python -m classifier.resolver sheet / run-batch)"],
            [f"Rows: one per page, {n_pages} pages from {n_files} files."],
            ["Link ladder: R1 floor rule (Even-printed UHID in registry, one individual, name agrees, admission consistent); R2 scored match (Fellegi-Sunter weights, T_link and T_margin, anchor + name gate); R3 issuer-aware re-read (Sonnet: who issued each number); R4 adjudication on page images (Opus) with R5 independent confirmation (Gemini), both must name the same candidate; FAMILY folder family; R6 unresolved."],
            ["Only numbers printed by Even count as UHID / IP evidence. Numbers from other hospitals or labs never anchor a link."],
            ["Folder family: a file with no page-level link joins the single patient the other files of its folder link to, unless anything in it contradicts: a different Even UHID (unless an OCR misread of the folder patient's), a non-relative different name, or a date outside the patient's visits and the folder's dates (+-7 days). Folders with more than one page-linked patient never link this way."],
            ["Admission: by IP number, else document date inside the admission window, else the single admission when the document has no date; ambiguous or unmatched left blank."],
            ["Link status counts (pages): " + ", ".join(f"{k} {v}" for k, v in stat.items())],
            ["Linked files by rung: " + ", ".join(f"{k} {v}" for k, v in sorted(rungs.items()))],
            ["Read-only: nothing is written to Pulse or any production system."]]


def build(results, files, pages, idrows, reg, out, docs=None):
    from openpyxl import Workbook
    rows, stat = rows_for(results, files, pages, idrows, reg, docs)
    wb = Workbook(write_only=True)
    def sheet(title, hdr, data):
        ws = wb.create_sheet(title); ws.append(hdr)
        for x in data: ws.append(x)
    hdr = PAGES_HDR + (DOC_HDR if docs is not None else [])
    sheet("Pages", hdr, rows)
    pat = collections.OrderedDict()
    for x in rows:
        if not x[1]: continue
        P = pat.setdefault(x[1], {"hosp": x[0], "name": x[5], "files": set(), "pages": 0, "forms": collections.Counter(), "dates": set()})
        P["files"].add(x[12]); P["pages"] += 1; P["forms"][x[15] or x[14]] += 1
        if x[9]: P["dates"].add(x[9])
    sheet("Patients", ["Hospital", "UHID", "Patient name", "Files", "Pages", "First date", "Last date", "Forms present (pages)"],
          [[v["hosp"], u, v["name"], len(v["files"]), v["pages"], min(v["dates"]) if v["dates"] else "", max(v["dates"]) if v["dates"] else "",
            "; ".join(f"{k} ({n})" for k, n in v["forms"].most_common())] for u, v in sorted(pat.items())])
    sheet("Unlinked", hdr, [x for x in rows if x[2] == "unlinked"])
    rungs = collections.Counter(r["rung"] for r in results if r["status"] == "linked")
    sheet("Method", ["Notes"], method_notes(stat, rungs, len({x[12] for x in rows}), len(rows), doc_counts(docs) if docs else None))
    wb.save(out)
    return {"pages": len(rows), "files": len({x[12] for x in rows}), "patients": len(pat), **dict(stat), **({"documents": doc_counts(docs)} if docs else {})}
