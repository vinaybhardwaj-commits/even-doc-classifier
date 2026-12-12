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
    for k in CO.EVEN_GROUPS + ("department", "specialty", "treating_doctor", "payer", "scheme", "diagnoses", "procedures"):
        assert c[k]["value"] is None and c[k]["source"] is None


def test_kx_and_even_exports(tmp_path):
    d = str(tmp_path)
    write(d, "kx_ip_admissions_x.csv", [{"uhid": "UHID-1", "encounter_id": "IP-1", "admission_date_time": "2026-05-01 10:00:00", "admission_type": "Elective", "treating_department_name": "General Surgery",
                                          "current_treating_doctor": "Dr A", "payer_name": "Acme TPA", "scheme": "Corp", "current_treating_doctor_speciality": "Surgery"}])
    write(d, "kx_ot_notes_x.csv", [{"uhid": "UHID-1", "encounter_id": "IP-1", "surgery_name": "LSCS"}])
    write(d, "even_membership_x.csv", [{"kx_uhid": "UHID-1", "plan_name": "Gold", "status": "active", "start_date": "2026-01-01", "end_date": "2026-12-31", "account_type": "B2B", "corporate_name": "Acme"}])
    write(d, "even_programmes_x.csv", [{"kx_uhid": "UHID-1", "programme": "Diabetes", "status": "active", "enrolled_on": "2026-02-01"}])
    write(d, "care_manager_calls_x.csv", [{"kx_uhid": "UHID-1", "call_time": "2026-05-06 11:00:00"}, {"kx_uhid": "UHID-1", "call_time": "2027-01-01 11:00:00"}])
    write(d, "surgery_cases_x.csv", [{"kx_uhid": "UHID-1", "case_id": "C1", "status": "done", "appropriateness": "appropriate", "created_at": "2026-05-02"}])
    src = CO.Sources(d); c = CO.admission_cohort("UHID-1", "IP-1", V[("UHID-1", "IP-1")], CO.visit_index(V), src)
    assert c["department"] == {"value": "General Surgery", "source": "kx_ip_admissions"} and c["treating_doctor"]["value"] == "Dr A" and c["payer"]["value"] == "Acme TPA"
    assert c["admission_type"]["value"] == "maternity"                      # LSCS from the OT note (KX) beats "surgical"
    assert c["procedures"]["value"][0] == {"name": "lower segment caesarean section", "code": None, "code_system": None, "source": "kx_ot_notes"}
    m = c["membership"]["value"]; assert m["is_member_at_admission"] and m["plan_name"] == "Gold" and m["account_type"] == "b2b" and m["corporate_name"] == "Acme"
    assert c["programmes"]["value"][0]["programme"] == "Diabetes"
    assert c["care_manager_followup"]["value"] == {"recorded": True, "calls": 1, "last_call": "2026-05-06", "matched_by": ["date_window"]}   # the 2027 call is outside admission..discharge+30d
    assert c["surgery_cases"]["value"][0]["case_id"] == "C1"
    out = CO.admission_cohort("UHID-1", "IP-2", V[("UHID-1", "IP-2")], CO.visit_index(V), src)
    assert out["membership"]["value"]["is_member_at_admission"] is True and out["surgery_cases"]["value"] is None and out["department"]["value"] is None   # KX row of another admission is not borrowed
    # a UHID absent from the membership export: null, never "not a member"
    assert CO.admission_cohort("UHID-2", "IP-9", V[("UHID-2", "IP-9")], CO.visit_index(V), src)["membership"]["value"] is None


def test_membership_not_active_and_coding():
    class S(CO.Sources):
        pass
    import tempfile
    d = tempfile.mkdtemp(); write(d, "even_membership.csv", [{"kx_uhid": "UHID-1", "plan_name": "Gold", "start_date": "2026-06-01", "account_type": "retail"}])
    c = CO.admission_cohort("UHID-1", "IP-1", V[("UHID-1", "IP-1")], CO.visit_index(V), CO.Sources(d))
    assert c["membership"]["value"]["is_member_at_admission"] is False and c["membership"]["value"]["plan_name"] is None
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
