"""Catalogue v1.3 (10 Dec 2026): fold the Race Course Road (Feb–Sep 2026) unknown printed titles into the form catalogue.
Input: Opus title proposals (raw_title, decision existing|new, existing_code or new-form fields). Orchestrator rulings:
synonym new codes merged (MERGE below); handwritten letter-style consents are CONSENT_PROCEDURE_TREATMENT."""
import csv, json, sys, os, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from title_map import norm
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "taxonomy")
MERGE = {"SCOPE_OF_SERVICES": "HOSPITAL_SCOPE_OF_SERVICES", "HOSPITAL_SERVICES_SCOPE": "HOSPITAL_SCOPE_OF_SERVICES",
         "ICU_DAILY_FAMILY_COUNSELLING": "ICU_DAILY_FAMILY_COUNSELLING_CONSENT",
         "DRUG_PACKAGING_LABEL_COPY": "MEDICATION_PACKAGING_SCAN", "DRUG_PACKAGING_SCAN": "MEDICATION_PACKAGING_SCAN", "MEDICATION_PACKAGING_LABEL": "MEDICATION_PACKAGING_SCAN",
         "SURGERY_SCHEDULING_ADDITIONAL_INFO": "SURGERY_BOOKING_ADDITIONAL_INFO", "SURGERY_ADMISSION_REQUEST_INFO": "SURGERY_BOOKING_ADDITIONAL_INFO", "SURGERY_ADMISSION_REQUEST": "SURGERY_BOOKING_ADDITIONAL_INFO",
         "SURGERY_CONFIRMATION_SHEET": "SURGERY_CONFIRMATION", "CONSENT_HAIR_TRANSPLANT_INFORMATION": "CONSENT_HAIR_TRANSPLANT"}
TO_EXISTING = {"CONSENT_INFORMED_WRITTEN_LETTER": "CONSENT_PROCEDURE_TREATMENT", "CONSENT_SURGERY_WRITTEN_LETTER": "CONSENT_PROCEDURE_TREATMENT",
               "CONSENT_WRITTEN_LETTERHEAD": "CONSENT_PROCEDURE_TREATMENT"}
NOT_TITLES = {"EVEN HOSPITALS", "ಈವನ್ ಆಸ್ಪತ್ರೆ", "PRESCRIPTION", "OF SERVICES", "SERVICES"}
NON_FORM = {"SEPARATOR_OR_NON_RECORD", "BLANK_OR_STRUCK_THROUGH", "NOT_A_FORM_TITLE"}
def main(proposals):
    cat = list(csv.DictReader(open(f"{ROOT}/form_catalogue.csv"))); fields = list(cat[0].keys())
    by = {r["form_code"]: r for r in cat}
    l2 = list(csv.DictReader(open(f"{ROOT}/even_document_lexicon_l2_ehrc_paper.csv"))); l2f = list(l2[0].keys())
    l1_valid = {r["l1_class"] for r in csv.DictReader(open(f"{ROOT}/even_document_lexicon_l1.csv"))}
    fam_l1 = collections.Counter(); [fam_l1.update({(r["family"], r["l1_class"]): 1}) for r in l2]
    def l1_for(fam, prop):
        if prop in l1_valid: return prop
        c = [(n, l1) for (f, l1), n in fam_l1.items() if f == fam]
        return max(c)[1] if c else "PATIENT_CHART"
    stats = collections.Counter(); bad = []
    for p in map(json.loads, open(proposals)):
        t = p["raw_title"]; d = p.get("decision")
        # Title rules must be unambiguous: skip single-page titles, fragments, letterheads and non-form targets (they stay on the model panel).
        if p.get("n_pages", 0) < 2 or len(norm(t)) < 10 or norm(t) in NOT_TITLES: stats["skipped_weak_title"] += 1; continue
        if (p.get("existing_code") or "") in NON_FORM: stats["skipped_nonform_target"] += 1; continue
        if d == "existing": code = p.get("existing_code")
        elif d == "new":
            code = MERGE.get(p["code"], p["code"]); code = TO_EXISTING.get(code, code)
        else: stats["skipped_" + str(d)] += 1; continue
        if code in by:
            row = by[code]; vs = [v for v in row["title_variants"].split(" | ") if v.strip()]
            if norm(t) not in {norm(v) for v in vs}: vs.append(t); row["title_variants"] = " | ".join(vs); stats["variant_added"] += 1
            continue
        if d == "existing": bad.append((t, code)); continue
        row = {k: "" for k in fields}
        row.update(form_code=code, form_name=p.get("title") or code.replace("_", " ").title(), family=p.get("family") or "OTHER",
                   title_variants=t, pages="0", vendor_code="", pulse_class=p.get("pulse_class") or "PATIENT_CHART", untitled_cues=p.get("untitled_look", ""))
        cat.append(row); by[code] = row; stats["new_form"] += 1
        l2.append({**{k: "" for k in l2f}, "l1_class": l1_for(row["family"], p.get("l1_class")), "form_code": code, "form_name": row["form_name"],
                   "family": row["family"], "pulse_class": row["pulse_class"], "pages": "0", "title_variants": t, "untitled_cues": row["untitled_cues"]})
    l2_by = {r["form_code"]: r for r in l2}
    for r in cat:
        if r["form_code"] in l2_by: l2_by[r["form_code"]]["title_variants"] = r["title_variants"]
    w = csv.DictWriter(open(f"{ROOT}/form_catalogue.csv", "w", newline=""), fieldnames=fields); w.writeheader(); w.writerows(cat)
    w = csv.DictWriter(open(f"{ROOT}/even_document_lexicon_l2_ehrc_paper.csv", "w", newline=""), fieldnames=l2f); w.writeheader(); w.writerows(l2)
    print(dict(stats), "forms now", len(cat), "invalid existing codes", bad[:10])
if __name__ == "__main__": main(sys.argv[1])
