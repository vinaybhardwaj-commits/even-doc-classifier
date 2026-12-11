"""Build the stratified 200-page dev sample (seeded). Poor scans picked by image stats; Kannada by a Gemini Flash screen."""
import os, sys, json, random, re
import numpy as np, cv2
from concurrent.futures import ThreadPoolExecutor
from .common import *

STRATA = {  # name: (n, form codes or None)
 "printed_filled": (50, "ADMISSION_SLIP FACESHEET DISCHARGE_SUMMARY FINANCIAL_ESTIMATION_FORM DISCHARGE_CLEARANCE_SLIP SURGERY_CLEARANCE_SLIP CONSENT_PROCEDURE_TREATMENT CONSENT_ANAESTHESIA CONSENT_HOSPITALIZATION DISCHARGE_HANDOVER_FORM SURGICAL_SAFETY_TIME_OUT ID_DOCUMENT_COPY INITIAL_FINANCIAL_COUNSELLING_SHEET".split()),
 "handwritten": (50, "HANDWRITTEN_NOTE_UNTITLED PROGRESS_NOTE OPERATIVE_NOTE_HANDWRITTEN REGULAR_DRUG_PRESCRIPTIONS ER_ASSESSMENT_AND_OBSERVATION NURSES_PROGRESS_NOTES CROSS_CONSULT_REPLY OPD_RECORD NARCOTIC_PRESCRIPTION".split()),
 "tables": (30, "VITALS_CHART ICU_OBSERVATION_CHART WARD_DRUG_CHART IV_INFUSION_THERAPY MEDICATION_ADMINISTRATION_RECORD HOURLY_BLOOD_SUGAR_CHART GIRTH_MONITORING_CHART NICU_OBSERVATION_CHART".split()),
 "outside_reports": (20, "OUTSIDE_REPORT LAB_BIOCHEMISTRY LAB_SEROLOGY LAB_HEMATOLOGY LAB_IMMUNOLOGY LAB_REPORT_GENERIC XRAY_REPORT MRI_REPORT CT_REPORT ULTRASOUND_REPORT DOPPLER_REPORT RADIOLOGY_DEPARTMENT_REPORT ABG_REPORT ECHO_REPORT".split()),
}
SKIP = {"SEPARATOR_OR_NON_RECORD", "BLANK_OR_STRUCK_THROUGH"}

def scan_stats(pid):
    g = cv2.imread(os.path.join(PAGES, pid + ".png"), cv2.IMREAD_GRAYSCALE)
    g = cv2.resize(g, (g.shape[1] // 2, g.shape[0] // 2))
    lo, hi = np.percentile(g, [2, 98]); contrast = float(hi - lo)
    sharp = float(cv2.Laplacian(g, cv2.CV_64F).var())
    return contrast, sharp

def poor_score(contrast, sharp):  # higher = worse scan
    return -contrast - 0.5 * np.log1p(sharp) * 10

def kannada_screen(ids, workers=8):
    from google import genai; from google.genai import types
    c = genai.Client(vertexai=True, project="clinical-infra", location="asia-south1")
    def one(i):
        try:
            r = c.models.generate_content(model="gemini-3.5-flash", contents=[types.Part.from_bytes(data=page_jpeg(i, 1200), mime_type="image/jpeg"),
                "Does this page contain Kannada script (ಕನ್ನಡ) text? Answer only YES or NO."], config=types.GenerateContentConfig(temperature=0))
            return i, "YES" in (r.text or "").upper()
        except Exception: return i, False
    with ThreadPoolExecutor(workers) as ex: return [i for i, k in ex.map(one, ids) if k]

def build(seed=7):
    rnd = random.Random(seed); lab = labels(); by = {}
    for i, f in lab.items(): by.setdefault(f, []).append(i)
    chosen = {}; used = set()
    for name, (n, codes) in STRATA.items():
        pool = [i for f in codes for i in by.get(f, [])]; rnd.shuffle(pool)
        pick = pool[:n]; chosen[name] = pick; used.update(pick)
    # poor scans: image stats over a random 1500-page subset
    allids = [i for i, f in lab.items() if f not in SKIP and i not in used]; rnd.shuffle(allids)
    cand = allids[:1500]
    with ThreadPoolExecutor(8) as ex: st = list(ex.map(scan_stats, cand))
    order = sorted(range(len(cand)), key=lambda k: -poor_score(*st[k]))
    chosen["poor_scans"] = [cand[k] for k in order[:30]]; used.update(chosen["poor_scans"])
    # kannada: screen 500 random pages from the rest
    rest = [i for i in allids[1500:] + allids[:0] if i not in used][:500] or [i for i in allids if i not in used][:500]
    kn = kannada_screen(rest)
    chosen["kannada"] = kn[:20]
    chosen["_kannada_screened"] = len(rest); chosen["_kannada_hits"] = len(kn)
    return chosen

if __name__ == "__main__":
    ch = build(); json.dump(ch, open(os.path.join(WORK, "sample.json"), "w"), indent=1)
    print({k: (len(v) if isinstance(v, list) else v) for k, v in ch.items()})
