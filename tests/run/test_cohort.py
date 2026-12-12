import csv, datetime, json, os
from classifier.run import cohort as CO


def visits(*rows):
    return {(u, e): {"uhid": u, "encounter_id": e, "visit_type": t, "visit_date": a, "discharge_date": d} for u, e, t, a, d in rows}


V = visits(("UHID-1", "IP-1", "IP", "2026-05-01 10:00:00+05:30", "2026-05-04 10:00:00+05:30"),
           ("UHID-1", "IP-2", "IP", "2026-05-20 10:00:00+05:30", "2026-05-20 18:00:00+05:30"),
           ("UHID-1", "ER-3", "ER", "2026-05-21 10:00:00+05:30", "2026-05-21 12:00:00+05:30"),
           ("UHID-2", "IP-9", "IP", "2026-05-20 10:00:00+05:30", "2026-05-22 10:00:00+05:30"))


def write(d, name, rows):
    with open(os.path.join(d, name), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=sorted({k for r in rows for k in r})); w.writeheader(); w.writerows(rows)


def test_visits_only_dates_los_readmission_and_nulls():
    src = CO.Sources(None); vix = CO.visit_index(V)
    c = CO.admission_cohort("UHID-1", "IP-2", V[("UHID-1", "IP-2")], vix, src)
    assert c["length_of_stay_days"]["value"] == 0 and c["admission_date"]["value"] == "2026-05-20"
    assert c["readmission_30d"]["value"]["is_readmission"] and c["readmission_30d"]["value"]["days_since_previous_discharge"] == 16
    assert c["admission_type"]["value"] == "daycare"                 # same-day IP, flagged derived
    first = CO.admission_cohort("UHID-1", "IP-1", V[("UHID-1", "IP-1")], vix, src)
    assert not first["readmission_30d"]["value"]["is_readmission"] and first["readmission_30d"]["value"]["readmitted_within_30d"] is True   # ER-3 is not an admission, IP-2 is
    other = CO.admission_cohort("UHID-2", "IP-9", V[("UHID-2", "IP-9")], vix, src)
    assert other["admission_type"]["value"] is None and other["admission_type"]["source"] is None     # no KX: "medical" is never guessed
    for k in ("department", "specialty", "treating_doctor", "payer", "payer_type", "scheme", "diagnoses", "procedures"):
        assert c[k]["value"] is None and c[k]["source"] is None
    for k in CO.EVEN_GROUPS: assert c[k] == {"value": None, "source": "not_available"}


def _kx(d):
    write(d, "kx_ip_admissions_1212.csv", [
        {"uhid": "UHID-1", "encounter_id": "IP-1", "identifier": "IP-1", "admission_date_time": "2026-05-01T10:00:00+05:30", "admission_type": "Elective", "encounter_type": "ip_admission", "patient_type": "IP",
         "treating_department_name": "Clinical", "treating_sub_department_name": "General Surgery", "current_treating_doctor": "Dr A", "current_treating_doctor_speciality": "General Surgery", "payer_name": "Acme TPA", "payer_type": "tpa", "scheme": "Plus"},
        {"uhid": "UHID-1", "encounter_id": "ER-3", "identifier": "ER-3", "admission_date_time": "2026-05-21T10:00:00+05:30", "admission_type": "Emergency", "encounter_type": "er_admission", "patient_type": "ER", "current_treating_doctor_speciality": "Emergency Medicine"},
        {"uhid": "UHID-2", "encounter_id": "IP-9", "admission_date_time": "2026-05-20T10:00:00+05:30", "admission_type": "Elective", "patient_type": "IP", "current_treating_doctor_speciality": "Internal Medicine"}])


def test_kx_and_even_exports(tmp_path):
    d = str(tmp_path); _kx(d)
    write(d, "even_membership_1212.csv", [{"kx_uhid": "UHID-1", "membership_id": "M1", "plan": "PLUS", "status": "ACTIVE", "corporate_id": "C9", "account_type": "b2b", "relation_to_primary": "SELF", "member_created": "2026-01-01T10:00:00.000+05:30"},
                                         {"kx_uhid": "UHID-3", "plan": "LITE", "status": "EXPIRED", "account_type": "retail", "member_created": "2026-01-01T10:00:00+05:30"}])
    write(d, "surgery_cases_1212.csv", [{"kx_uhid": "UHID-1", "case_id": "C1", "case_type": "SURGERY", "procedure_name": "Hernia Repair", "diagnosis_name": "Inguinal hernia", "status": "ADMITTED", "admission__admitted_at": "2026-05-01T11:00:00+05:30", "admission__discharged_at": "2026-05-04T10:00:00+05:30"},
                                        {"kx_uhid": "UHID-1", "case_id": "C2", "case_type": "SURGERY", "procedure_name": "Other", "status": "PRESCRIBED", "created_at": "2026-05-01T11:00:00"}])    # no admission link: not matched by created_at
    write(d, "surgery_recommendations_1212.csv", [{"patient_uhid": "UHID-1", "prescription_date": "2026-04-25", "surgery_recommended": "yes", "surgery_type": "hernia"},
                                                  {"patient_uhid": "UHID-1", "prescription_date": "2026-04-26"}, {"patient_uhid": "UHID-1", "prescription_date": "2026-01-01", "surgery_recommended": "yes"}])
    src = CO.Sources(d); vix = CO.visit_index(V); c = CO.admission_cohort("UHID-1", "IP-1", V[("UHID-1", "IP-1")], vix, src)
    assert c["department"]["value"] == "Clinical" and c["specialty"] == {"value": "General Surgery", "source": "kx_ip_admissions"} and c["treating_doctor"]["value"] == "Dr A"
    assert c["payer"]["value"] == "Acme TPA" and c["payer_type"]["value"] == "tpa" and c["scheme"]["value"] == "Plus"
    assert [h["case_id"] for h in c["surgery_cases"]["value"]] == ["C1"]
    assert c["procedures"]["value"][0]["name"] == "hernia repair" and c["procedures"]["value"][0]["source"] == "db13:surgery_cases"
    assert c["diagnoses"]["value"][0]["name"] == "inguinal hernia" and c["admission_type"]["value"] == "surgical"      # "Elective" says nothing; the admitted surgery case does
    m = c["membership"]["value"]; assert m["is_member_at_admission"] is True and m["plan_name"] == "PLUS" and m["account_type"] == "b2b" and m["b2b_corporate"] is True
    assert [h["prescription_date"] for h in c["surgery_recommendations"]["value"]] == ["2026-04-25"]       # all-null row and the old one are not recommendations for this admission
    assert c["programme_eligible"] == {"value": None, "source": "not_available"} and c["care_manager_followup"]["source"] == "not_available"
    er = CO.admission_cohort("UHID-1", "ER-3", V[("UHID-1", "ER-3")], vix, src)
    assert er["admission_type"] == {"value": "emergency", "source": "kx_ip_admissions"} and er["surgery_cases"]["value"] is None and er["department"]["value"] is None   # nothing borrowed from IP-1
    med = CO.admission_cohort("UHID-2", "IP-9", V[("UHID-2", "IP-9")], vix, src)
    assert med["admission_type"] == {"value": "medical", "source": "derived:kx_no_procedure_nonsurgical_dept"} and med["membership"]["value"] is None
    surg = CO.admission_cohort("UHID-1", "IP-1", {**V[("UHID-1", "IP-1")]}, vix, CO.Sources(None)); assert surg["admission_type"]["value"] is None


def test_membership_at_admission_is_only_what_the_export_proves(tmp_path):
    d = str(tmp_path)
    write(d, "even_membership_1212.csv", [{"kx_uhid": "UHID-1", "plan": "GOLD", "status": "ACTIVE", "account_type": "retail", "member_created": "2026-06-01T00:00:00+05:30"},
                                         {"kx_uhid": "UHID-2", "plan": "LITE", "status": "EXPIRED", "account_type": "retail", "member_created": "2026-01-01T00:00:00+05:30"}])
    src = CO.Sources(d); vix = CO.visit_index(V)
    c = CO.admission_cohort("UHID-1", "IP-1", V[("UHID-1", "IP-1")], vix, src)
    assert c["membership"]["value"]["is_member_at_admission"] is False and c["membership"]["value"]["basis"] == "created_after_admission"
    c2 = CO.admission_cohort("UHID-2", "IP-9", V[("UHID-2", "IP-9")], vix, src)
    assert c2["membership"]["value"]["is_member_at_admission"] is None and c2["membership"]["value"]["status_now"] == "EXPIRED"      # status now, no dates: undetermined
    # codes only when printed with their system
    assert CO.split_code("Type 2 diabetes mellitus (E11.9)", "dx")[1:] == ("E11.9", "ICD-10-CM")
    assert CO.split_code("Type 2 diabetes mellitus", "dx")[1:] == (None, None)
    assert CO.split_code("Vitamin B12 deficiency", "dx")[1] is None
    assert CO.split_code("Lap cholecystectomy ICD-10-PCS 0FT44ZZ", "proc")[1:] == ("0FT44ZZ", "ICD-10-PCS")
    assert CO.split_code("Appendectomy SNOMED 80146002", "proc")[1:] == ("80146002", "SNOMED-CT")
    assert CO.split_code("Appendectomy 80146002", "proc")[1] is None


def test_doc_terms_pool_within_encounter_only():
    ft = {"diagnoses": ["Dengue fever (A90)"], "procedure_types": ["None"]}
    dx = CO.page_terms(ft, "DISCHARGE_SUMMARY", "dx"); pr = CO.page_terms(ft, "DISCHARGE_SUMMARY", "proc")
    assert dx[0]["name"] == "dengue fever" and pr == []
    c = CO.admission_cohort("UHID-2", "IP-9", V[("UHID-2", "IP-9")], CO.visit_index(V), CO.Sources(None), [("DISCHARGE_SUMMARY", dx, pr, "DISCHARGE_SUMMARY")])
    assert c["diagnoses"]["value"][0]["source"] == "page_fields:DISCHARGE_SUMMARY" and c["admission_type"]["value"] is None


def test_programmes_and_care_manager(tmp_path):
    d = str(tmp_path)
    write(d, "even_programmes_1212.csv", [
        {"kx_uhid": "UHID-1", "programme_code": "DIABETES_PROGRAMME", "has_joined": "true", "joined_date": "2026-04-01", "start_date": "2026-04-01T00:00:00+05:30", "end_date": "2026-07-01T00:00:00+05:30"},
        {"kx_uhid": "UHID-1", "programme_code": "OBESITY_PROGRAMME", "has_joined": "true", "joined_date": "2026-06-01", "start_date": "2026-06-01", "end_date": "2026-12-01"},    # starts after the admission
        {"kx_uhid": "UHID-1", "programme_code": "CVD_PREVENTION_PROGRAMME", "has_joined": "", "eligible_date": "2026-03-01"},
        {"kx_uhid": "UHID-1", "programme_code": "PREDIABETES_PROGRAMME", "has_joined": "", "eligible_date": "2026-12-11"}])         # eligibility computed after the admission
    write(d, "care_manager_calls_1212.csv", [
        {"kx_uhid": "UHID-1", "call_source": "post_hospital_followup", "outcome": "AGREED_WITH_EVEN_FACILITY", "detail": "REFERRED x"},
        {"kx_uhid": "UHID-1", "call_source": "post_hospital_followup", "outcome": "UNKNOWN", "detail": "TEST data"},
        {"kx_uhid": "UHID-2", "call_source": "post_hospital_followup", "outcome": "UNKNOWN", "detail": "TEST data"},
        {"kx_uhid": "UHID-2", "call_source": "cdmss_care_call", "call_time": "2026-05-25T10:00:00+05:30", "outcome": "REACHED"},
        {"kx_uhid": "UHID-2", "call_source": "cdmss_care_call", "call_time": "2026-07-25T10:00:00+05:30", "outcome": "REACHED"}])
    src = CO.Sources(d); vix = CO.visit_index(V)
    c = CO.admission_cohort("UHID-1", "IP-1", V[("UHID-1", "IP-1")], vix, src)
    assert [p["programme"] for p in c["programme_enrolled"]["value"]] == ["DIABETES_PROGRAMME"] and [p["programme"] for p in c["programme_eligible"]["value"]] == ["CVD_PREVENTION_PROGRAMME"]
    # UHID-1 has two known admissions (IP-1, IP-2): an undated follow-up row cannot be tied to either
    f = c["care_manager_followup"]["value"]; assert f["post_hospital_followup_present"] is None and f["matched_by"] == "ambiguous_undated" and f["patient_followup_rows"] == 1 and f["recorded"] is None
    c2 = CO.admission_cohort("UHID-2", "IP-9", V[("UHID-2", "IP-9")], vix, src)
    f2 = c2["care_manager_followup"]["value"]; assert f2["cdmss_calls_within_30d_after_discharge"] == 1 and f2["recorded"] is True and f2["matched_by"] == "cdmss_call_time" and f2["patient_followup_rows"] == 0    # TEST row skipped; the July call is > 30 d
    write(d, "care_manager_calls_1212.csv", [{"kx_uhid": "UHID-2", "call_source": "post_hospital_followup", "outcome": "DOESNT_WANT", "detail": "REFER"}])
    f3 = CO.admission_cohort("UHID-2", "IP-9", V[("UHID-2", "IP-9")], vix, CO.Sources(d))["care_manager_followup"]["value"]
    assert f3["post_hospital_followup_present"] is True and f3["post_hospital_followup_completed"] is True and f3["matched_by"] == "sole_admission"


def test_no_encounter_document_gets_patient_level_keys_only(tmp_path):
    d = str(tmp_path); _kx(d)
    write(d, "care_manager_calls_1212.csv", [{"kx_uhid": "UHID-2", "call_source": "post_hospital_followup", "outcome": "DOESNT_WANT", "detail": "REFER"}])
    write(d, "even_membership_1212.csv", [{"kx_uhid": "UHID-2", "plan": "PLUS", "status": "ACTIVE", "account_type": "retail", "member_created": "2026-01-01"}])
    write(d, "even_programmes_1212.csv", [{"kx_uhid": "UHID-2", "programme_code": "DIABETES_PROGRAMME", "has_joined": "", "eligible_date": "2026-03-01"}])
    write(d, "surgery_cases_1212.csv", [{"kx_uhid": "UHID-2", "case_id": "C", "case_type": "SURGERY", "procedure_name": "X", "admission__admitted_at": "2026-05-20T10:00:00"}])
    write(d, "surgery_recommendations_1212.csv", [{"patient_uhid": "UHID-2", "prescription_date": "2026-05-15", "surgery_recommended": "yes"}])
    src = CO.Sources(d); vix = CO.visit_index(V)
    for enc in (None, "pre_kx_altius"):                      # UHID-2 has exactly ONE known admission (IP-9): a document without a resolved encounter must not take it
        c = CO.admission_cohort("UHID-2", enc, None, vix, src, asof="2026-06-01")
        assert c["care_manager_followup"]["value"] is None and c["surgery_cases"]["value"] is None and c["surgery_recommendations"]["value"] is None
        for k in ("admission_date", "discharge_date", "length_of_stay_days", "readmission_30d", "specialty", "department", "admission_type", "payer", "procedures"): assert c[k]["value"] is None, k
        assert c["membership"]["value"]["plan_name"] == "PLUS" and c["membership"]["value"]["is_member_at_admission"] is True      # as of the document date
        assert [p["programme"] for p in c["programme_eligible"]["value"]] == ["DIABETES_PROGRAMME"]
    ok = CO.admission_cohort("UHID-2", "IP-9", V[("UHID-2", "IP-9")], vix, src)
    assert ok["care_manager_followup"]["value"]["matched_by"] == "sole_admission"
    rows = [{"doc_id": "a", "kx_uhid": "UHID-2", "admission": {"encounter_id": None}, "cohort": c}, {"doc_id": "b", "kx_uhid": "UHID-2", "admission": {"encounter_id": None}, "cohort": c},
            {"doc_id": "c", "kx_uhid": "UHID-2", "admission": {"encounter_id": "IP-9"}, "cohort": ok}]
    assert CO.coverage(rows, src)["admissions"] == 1                                    # no-encounter documents do not form an admission
    lines = CO.index_csv(rows).decode().splitlines()
    assert not any(l.endswith(",admission") and "UHID-2|," in l for l in lines) and not any(",UHID-2|," in l or l.split(",")[2] == "UHID-2|" for l in lines[1:])


def test_known_admissions_count_kx_rows_and_other_hospital_rows_excluded(tmp_path):
    d = str(tmp_path); _kx(d)
    write(d, "care_manager_calls_1212.csv", [{"kx_uhid": "UHID-1", "call_source": "post_hospital_followup", "outcome": "UNKNOWN", "detail": "REFER"}])
    write(d, "kx_discharge_summary_records_1212.csv", [{"uhid": "UHID-2", "ipd_no": "IP-77", "admission_date_time": "2026-04-01T10:00:00", "hospital_uid": "H1"}])
    src = CO.Sources(d); vix = CO.visit_index(V)
    c = CO.admission_cohort("UHID-2", "IP-9", V[("UHID-2", "IP-9")], vix, src)
    assert (c["care_manager_followup"]["value"] or {}).get("matched_by") in (None, "ambiguous_undated")        # the KX discharge record shows a second admission (and UHID-2 has no follow-up rows anyway)
    # KX row of another hospital, same UHID + same date, never matched by the date fallback
    write(d, "kx_ip_admissions_1212.csv", [{"uhid": "UHID-2", "encounter_id": "OTHER-1", "admission_date_time": "2026-05-20T10:00:00", "hospital_uid": "H2", "treating_department_name": "Cardiology"}])
    src = CO.Sources(d)
    assert CO.admission_cohort("UHID-2", "IP-9", V[("UHID-2", "IP-9")], vix, src, hospital_uid="H1")["department"]["value"] is None
    assert CO.admission_cohort("UHID-2", "IP-9", V[("UHID-2", "IP-9")], vix, src, hospital_uid="H2")["department"]["value"] == "Cardiology"


def test_surgery_recommendation_not_from_previous_stay(tmp_path):
    d = str(tmp_path)
    write(d, "surgery_recommendations_1212.csv", [{"patient_uhid": "UHID-1", "prescription_date": "2026-05-03", "surgery_recommended": "yes"},       # written during IP-1 (ended 05-04)
                                                  {"patient_uhid": "UHID-1", "prescription_date": "2026-05-10", "surgery_recommended": "no"}])
    c = CO.admission_cohort("UHID-1", "IP-2", V[("UHID-1", "IP-2")], CO.visit_index(V), CO.Sources(d))
    assert [h["prescription_date"] for h in c["surgery_recommendations"]["value"]] == ["2026-05-10"]
