"""Build the Even document lexicon v1: level 1 = Even-wide document class (rationalised from monorepo
medicalpb.MedicalDocumentType, 38 values), level 2 = EHRC paper forms (form_catalogue.csv) mapped onto it.
Counts from Metabase db13, 9 Dec 2026 (all_documents classification types; dpipe_claim_document_types)."""
import csv, os
D = os.path.join(os.path.dirname(__file__), "..", "taxonomy")
L1 = [  # code, name, absorbs (MedicalDocumentType values), description
 ("PRESCRIPTION","Prescription","PRESCRIPTION|EXTERNAL_PRESCRIPTION","Doctor's medication or investigation orders for a patient, Even or outside. Rule v1.2: any OPD or consult sheet that carries a medication or investigation order block (Rx, drug-dose-frequency lines, tests advised) is PRESCRIPTION, even when it also has history, examination or diagnosis"),
 ("INVOICE","Invoice or bill","INVOICE","Pharmacy, lab, consultation or hospital bill, estimate, receipt, credit note"),
 ("LAB_REPORT","Laboratory report","LAB_REPORT|LAB_REPORTS|LAB_REPORTS_INTRO_CONSULTATION","Pathology and laboratory results"),
 ("RADIOLOGY_REPORT","Radiology report","RADIOLOGY_REPORT|RADIOLOGY_REPORTS","Written report of X-ray, USG, CT, MRI"),
 ("RADIOLOGY_IMAGE","Radiology or scan image","RADIOLOGY_IMAGES|DIAGNOSTIC_IMAGE","X-ray, CT, MRI films, ultrasound or echo image printouts, DICOM screenshots, scans photographed off a screen; images without a written report"),
 ("CLINICAL_PHOTO","Clinical photograph","MEDICAL_IMAGE","Photograph of a patient or body part for clinical purposes: wound, rash, swelling, injury, patient in bed"),
 ("NON_MEDICAL","Non-medical upload","","Personal or family photo, chat or app screenshot, unrelated document, photo of a screen or object with no clinical content; should not sit in a patient file"),
 ("DIAGNOSTIC_REPORT","Other diagnostic report","DIAGNOSTIC_REPORT|CARDIOLOGY|BIOMETRY_OR_SCAN_REPORT","ECG, echo, PFT, endoscopy, biometry and other non-lab, non-radiology tests"),
 ("PROCEDURE_RECORD","Procedure, surgery or anaesthesia record","PROCEDURE_REPORT","OT notes, anaesthesia records, procedure reports, surgical checklists"),
 ("DISCHARGE_SUMMARY","Discharge summary","DISCHARGE_SUMMARY","Discharge summary including advice on discharge (ruling 9 Dec 2026: a summary without advice is incomplete)"),
 ("CLINICAL_NOTES","Clinical notes","INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES|OUTPATIENT_PROGRESS_NOTES|DOCTOR_NOTES","Doctor and nursing notes, assessments, OPD and IPD progress notes, ER assessment. Rule v1.2: only when the page has no medication or investigation order block; current medicines listed as history do not count as an order"),
 ("PATIENT_CHART","Patient chart","PATIENT_CHART|VITAL_FORM","Vitals, intake-output, drug administration, blood sugar, ICU and nursing charts"),
 ("CONSENT_FORM","Consent form","CONSENT_FORM","Any signed consent or refusal"),
 ("ADMIN_RECORD","Administrative record","","Admission slip, facesheet, patient rights, orientation, transfer, quality checklists"),
 ("CLAIM_FORM","Insurance or claim document","CLAIM_FORM","Claim forms, cashless requests, pre-authorisation, insurer letters"),
 ("IDENTITY_DOCUMENT","Identity document","PATIENT_ID_PROOF|PAN_CARD","Aadhaar, PAN, insurance card and other ID copies"),
 ("BANK_DOCUMENT","Bank document","CANCELLED_CHEQUE_BANK_STATEMENT","Cancelled cheque, bank statement"),
 ("CERTIFICATE","Certificate","BIRTH_CERTIFICATE|IMMUN_CERTIFICATE|HOSPITAL_REGISTRATION_CERTIFICATE","Birth, immunisation, medical, fitness, death and registration certificates"),
 ("MEDICOLEGAL","Medicolegal document","FIR_COPY|DETAILED_INCIDENT_NARRATION|ALCOHOL_HISTORY","FIR, MLC intimation, police intimation, incident narration, alcohol history"),
 ("TC_DOCS","TC docs (meaning UNVERIFIED)","TC_DOCS","152,253 documents from account metadata and calendar events; meaning not yet confirmed with the Pulse team"),
 ("IMPLANT_RECORD","Implant or lens sticker record","LENS_STICKER","Implant and lens sticker sheets"),
 ("BLANK","Blank or struck-through page","BLANK","Unfilled, struck-through or near-empty page; keep the form type as a separate field when known"),
 ("MULTIPLE","Several documents in one file","MULTIPLE","A file that bundles different document classes"),
 ("OTHER","Other","OTHER|UNKNOWN|MISC_IMAGES","Medical document that fits no class; watched for new classes"),
]
counts = {  # all_documents classification types (db13, 9 Dec 2026)
 "PRESCRIPTION":1093420,"INVOICE":594704,"LAB_REPORT":338078,"TC_DOCS":152253,"OTHER":134768,"RADIOLOGY_REPORT":94469,"LAB_REPORTS_INTRO_CONSULTATION":61347,
 "DIAGNOSTIC_REPORT":55239,"RADIOLOGY_IMAGES":52246,"DISCHARGE_SUMMARY":15422,"CLAIM_FORM":9871,"OUTPATIENT_PROGRESS_NOTES":9572,"CANCELLED_CHEQUE_BANK_STATEMENT":3389,
 "MISC_IMAGES":1157,"DOCTOR_NOTES":1139,"DIAGNOSTIC_IMAGE":721,"PATIENT_CHART":536,"PATIENT_ID_PROOF":510,"INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES":396,"CONSENT_FORM":301,
 "IMMUN_CERTIFICATE":195,"MULTIPLE":118,"MEDICAL_IMAGE":113,"DETAILED_INCIDENT_NARRATION":106,"BLANK":101,"FIR_COPY":59,"BIRTH_CERTIFICATE":50,"ALCOHOL_HISTORY":24,
 "LAB_REPORTS":22,"CARDIOLOGY":11,"PAN_CARD":10,"RADIOLOGY_REPORTS":9,"EXTERNAL_PRESCRIPTION":7,"HOSPITAL_REGISTRATION_CERTIFICATE":4,"VITAL_FORM":3,"PROCEDURE_REPORT":3,"BIOMETRY_OR_SCAN_REPORT":1}
FAM = {"CONSENT":"CONSENT_FORM","DISCHARGE":"DISCHARGE_SUMMARY","ADMISSION_AND_ADMIN":"ADMIN_RECORD","NURSING_CHARTS":"PATIENT_CHART","ICU":"PATIENT_CHART",
       "ORDERS_AND_MEDICATION":"PATIENT_CHART","SURGERY_AND_ANAESTHESIA":"PROCEDURE_RECORD","CLINICAL_NOTES":"CLINICAL_NOTES","ASSESSMENT":"CLINICAL_NOTES",
       "EMERGENCY":"CLINICAL_NOTES","QUALITY_AND_SAFETY":"ADMIN_RECORD","MEDICOLEGAL":"MEDICOLEGAL","BILLING_AND_INSURANCE":"INVOICE","OTHER":"OTHER"}
PC = {"LAB_REPORTS":"LAB_REPORT","RADIOLOGY_REPORTS":"RADIOLOGY_REPORT","DIAGNOSTIC_REPORT":"DIAGNOSTIC_REPORT","DISCHARGE_SUMMARY":"DISCHARGE_SUMMARY","CONSENT_FORM":"CONSENT_FORM","INVOICE":"INVOICE"}
def l1_for(f):
    c = f["form_code"]
    for k, v in [("PRESCRIPTION","PRESCRIPTION"),("CLAIM","CLAIM_FORM"),("CASHLESS","CLAIM_FORM"),("INSURANCE","CLAIM_FORM"),("ID_DOCUMENT","IDENTITY_DOCUMENT"),
                 ("IMPLANT","IMPLANT_RECORD"),("BLANK","BLANK"),("SEPARATOR","OTHER"),("CERTIFICATE","CERTIFICATE"),("DEATH","CERTIFICATE"),("OUTSIDE_REPORT","DIAGNOSTIC_REPORT"),("ECHO","DIAGNOSTIC_REPORT"),("ECG","DIAGNOSTIC_REPORT")]:
        if k in c: return v
    if f["family"] == "INVESTIGATIONS": return PC.get(f["pulse_class"], "DIAGNOSTIC_REPORT")
    return FAM.get(f["family"], "OTHER")
forms = [r for r in csv.DictReader(open(os.path.join(D, "form_catalogue.csv"))) if r["form_code"] != "NOT_A_FORM_TITLE"]
for f in forms: f["l1_class"] = l1_for(f)
with open(os.path.join(D, "even_document_lexicon_l1.csv"), "w") as fh:
    w = csv.writer(fh); w.writerow(["l1_class","name","absorbs_medicaldocumenttype","firestore_documents_9dec2026","ehrc_paper_forms","ehrc_paper_pages","description"])
    for code, name, absorbs, desc in L1:
        n = sum(counts.get(a, 0) for a in absorbs.split("|") if a)
        fs = [f for f in forms if f["l1_class"] == code]
        w.writerow([code, name, absorbs, n, len(fs), sum(int(f["pages"] or 0) for f in fs), desc])
with open(os.path.join(D, "even_document_lexicon_l2_ehrc_paper.csv"), "w") as fh:
    w = csv.writer(fh); w.writerow(["l1_class","form_code","form_name","family","pulse_class","pages","title_variants","untitled_cues"])
    for f in sorted(forms, key=lambda f: (f["l1_class"], -int(f["pages"] or 0))):
        w.writerow([f["l1_class"], f["form_code"], f["form_name"], f["family"], f["pulse_class"], f["pages"], f["title_variants"], f["untitled_cues"]])
import collections
print(collections.Counter(f["l1_class"] for f in forms))
for code, *_ in L1: print(code, sum(counts.get(a,0) for a in dict((c,a) for c,_,a,_ in L1)[code].split("|") if a))
