"""Catalogue v1.4 (11 Dec 2026): EHBR (Altius HBR Layout) printed titles, built from catalogue v1.3.1 (taxonomy/form_catalogue.csv,
which is left unchanged). Input: taxonomy/ehbr_title_decisions_v1.4.csv, one row per EHBR title with >= 3 pages (Opus decision,
Gemini 3.5 Flash blind decision, agree yes/no; for the 12 disagreements a Fable 5.1 tiebreak). Agreed rows and
Fable tiebreak rows enter v1.4 through final_decision / final_form_code; decided_by says which. EHBR titles are added as hospital-scoped variants in a
new column hospital_title_variants ("EHBR:TITLE | ..."), so they decide a page only when the caller passes hospital="EHBR".
Writes taxonomy/form_catalogue_v1.4.csv and taxonomy/CHANGELOG_catalogue_v1.4.md."""
import csv, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from title_map import norm, HOSPITAL_COL
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "taxonomy")
SRC, DECISIONS = f"{ROOT}/form_catalogue.csv", f"{ROOT}/ehbr_title_decisions_v1.4.csv"
OUT, LOG = f"{ROOT}/form_catalogue_v1.4.csv", f"{ROOT}/CHANGELOG_catalogue_v1.4.md"
HOSPITAL = "EHBR"
# New EHBR forms: code -> (form_name, family, pulse_class, untitled_cues)
NEW_FORMS = {
    "NURSING_INITIAL_ASSESSMENT": ("Initial nursing assessment on admission", "ASSESSMENT", "PATIENT_CHART",
        "Nurse admission assessment: companion, valuables, orientation to environment, allergies, fall risk, activities of daily life"),
    "DOCTOR_INITIAL_ASSESSMENT": ("Doctor's initial assessment form (inpatient)", "ASSESSMENT", "PATIENT_CHART",
        "Doctor admission assessment: identity boxes, consultant, chief complaints with duration, history of present illness"),
    "DOCTOR_CARE_PLAN": ("Care plan (initial doctor's orders; medication orders go in the drug card)", "CLINICAL_NOTES", "PATIENT_CHART",
        "Curative/preventive/palliative/rehabilitative tick boxes, lab and radiology investigations, diet, physiotherapy, restraint, cross consultations"),
    "DISCHARGE_TRACKING_SHEET": ("Discharge tracking sheet (discharge process timings)", "DISCHARGE", "PATIENT_CHART",
        "Table of discharge steps with times: medicines returned, activity sheet to billing, bill clearance, summary explained, room vacated"),
    "PRE_OPERATIVE_ORDERS": ("Pre-operative orders (printed order set)", "ORDERS_AND_MEDICATION", "PATIENT_CHART",
        "Printed numbered pre-op orders (nil orally, enema, antibiotic before shifting, consent, prepare parts) ticked or struck by the doctor"),
    "POST_OPERATIVE_ORDERS": ("Post-operative orders (printed order set)", "ORDERS_AND_MEDICATION", "PATIENT_CHART",
        "Printed numbered post-op orders (nil orally, pulse/BP charting, IV fluids, injections, spirometry, early ambulation) ticked or struck"),
    "ANAESTHESIA_CARE_PATHWAY_COVER": ("Anaesthesia surgical care pathway (booklet cover)", "SURGERY_AND_ANAESTHESIA", "PATIENT_CHART",
        "Cover page of the anaesthesia booklet: title banner, department of anaesthesiology, name/age/UHID box"),
    "INSURANCE_CLAIM_VERIFICATION_LETTER": ("Insurance TPA request to verify / obtain copies of medical records", "BILLING_AND_INSURANCE", "PATIENT_CHART",
        "Letter from a TPA verification agency to the medical records officer naming an investigator to verify and copy the records"),
    "CONSENT_FORMULA_FEED": ("Consent for giving formula feed (newborn)", "CONSENT", "CONSENT_FORM",
        "Parent consent for formula feed: reasons tick table, necrotising enterocolitis risk statement, signature table"),
    "NEWBORN_POSTNATAL_ROUNDS_SHEET": ("Post natal rounds sheet (newborn day 1-3 rounds)", "CLINICAL_NOTES", "PATIENT_CHART",
        "Newborn daily round grid: birth and current weight, feeding, vitals, blood groups, screening, plan"),
    "NEWBORN_DISCHARGE_CHECKLIST": ("Newborn discharge check list", "DISCHARGE", "PATIENT_CHART",
        "Two-column checklist: breast feeding, vitamin K, vaccines, TCB/SBR, newborn screening, OAE, echo, discharge summary"),
}


def build(src=SRC, decisions=DECISIONS):
    cat = list(csv.DictReader(open(src))); fields = list(cat[0].keys())
    assert HOSPITAL_COL not in fields, "source must be catalogue v1.3.1 (no hospital column)"
    fields.append(HOSPITAL_COL)
    by = {r["form_code"]: r for r in cat}
    for r in cat: r[HOSPITAL_COL] = ""
    added_variants, added_forms, skipped = [], [], []
    for d in csv.DictReader(open(decisions)):
        t, code, dec = norm(d["title"]), d["final_form_code"], d["final_decision"]
        if d["decided_by"] == "fable_tiebreak": skipped.append(d)
        elif d["agree"] != "yes": raise ValueError(f"disagreed title without tiebreak: {t}")
        if dec == "not_a_title": code = "NOT_A_FORM_TITLE"
        if code not in by:
            assert code in NEW_FORMS, (t, code)  # new form (or a tiebreak map_to one of the v1.4 new forms)
            name, fam, pc, cues = NEW_FORMS[code]
            row = {k: "" for k in fields}
            row.update(form_code=code, form_name=name, family=fam, title_variants="", pages="0", vendor_code="", pulse_class=pc, untitled_cues=cues)
            cat.append(row); by[code] = row; added_forms.append((code, name, fam, pc))
        row = by[code]
        vs = [v for v in row[HOSPITAL_COL].split(" | ") if v]
        vs.append(f"{HOSPITAL}:{t}"); row[HOSPITAL_COL] = " | ".join(vs)
        added_variants.append((t, int(d["pages"]), dec, code, d["decided_by"]))
    return fields, cat, added_variants, added_forms, skipped


def main():
    fields, cat, av, af, sk = build()
    w = csv.DictWriter(open(OUT, "w", newline=""), fieldnames=fields); w.writeheader(); w.writerows(cat)
    L = ["# Form catalogue v1.4 changelog", "",
         "Built by `classifier/catalogue_v14.py` from catalogue v1.3.1 (`taxonomy/form_catalogue.csv`, unchanged) and "
         "`taxonomy/ehbr_title_decisions_v1.4.csv`. Every addition is scoped to hospital **EHBR** (Altius, HBR Layout): it sits in the new "
         "`hospital_title_variants` column and decides a page only when `load_title_map(..., hospital=\"EHBR\")` is used.", "",
         "Decisions: Opus looked at 2-4 sample pages per EHBR title with >= 3 pages; Gemini 3.5 Flash (Vertex, thinking 0) decided blind from the "
         "title, 2 sample pages and the catalogue. Titles both agreed on are in v1.4; the titles they disagreed on were settled by a "
         "**Fable tiebreak** (Fable 5.1) and are marked so below.", "",
         f"## New forms ({len(af)}, hospital EHBR)", "", "| form_code | name | family | pulse_class |", "| --- | --- | --- | --- |"]
    L += [f"| {c} | {n} | {f} | {p} |" for c, n, f, p in af]
    L += ["", f"## Added title variants ({len(av)}, hospital EHBR)", "", "| hospital | title | pages in EHBR sample | decision | form_code | decided by |", "| --- | --- | --- | --- | --- | --- |"]
    L += [f"| EHBR | {t} | {n} | {d} | {c} | {'Fable tiebreak' if b == 'fable_tiebreak' else 'Opus + Gemini agreed'} |" for t, n, d, c, b in sorted(av, key=lambda x: (x[3], -x[1]))]
    L += ["", f"## Fable tiebreak ({len(sk)} titles where Opus and Gemini disagreed)", "",
          "| hospital | title | pages | Opus | Gemini | Fable tiebreak (in v1.4) |", "| --- | --- | --- | --- | --- | --- |"]
    L += [f"| EHBR | {d['title']} | {d['pages']} | {d['decision']} {d['form_code']} | {d['gemini_decision']} {d['gemini_form_code']} | {d['final_decision']} {d['final_form_code']} |" for d in sk]
    open(LOG, "w").write("\n".join(L) + "\n")
    print(f"forms {len(cat)} (+{len(af)}), EHBR variants {len(av)}, of which Fable tiebreak {len(sk)}")


if __name__ == "__main__": main()
