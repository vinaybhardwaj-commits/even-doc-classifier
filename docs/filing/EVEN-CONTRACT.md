# EVEN filing contract for MRD scans (read-only research)
Source: Even monorepo `master` @ fac9807 (bare mirror, 10 Dec 2026). Paths below are repo-relative. Line numbers are approximate to ±5 because I read excerpts. **UNVERIFIED** = not seen in code or needs a live check.
Closest existing writer is `integrations/medical/medicalingestion/ingest.go` (Drive → GCS → Firestore for IPD files). Our pipeline should copy its write set exactly.

## 1. Firestore: what to write (three docs per scan)
| # | Path | Id | Written by / how | Citation |
|---|---|---|---|---|
| A | `accounts/{acc}/members/{mem}/miscellaneous_documents/{uid}` (`evenpb.MiscellaneousDocument`) | `uid` = `secrets.GetRandomUid()` | ingest.go in one txn, `OverwriteEntireDocument` | ingest.go:~400-422; db/schema.go:2345; medical_data.proto:611 |
| B | `all_documents/{uid2}` (`docclassifypb.Document`) | `uid2 = GetUidFromString(sourceUid + doc.uid)` | `UpsertDocuments` inline in the same txn, and again by the Firestore trigger on A | evenutil/upsert_all_documents.go:35,~150-185; evenhooks/upsert_all_documents.go:379-421 |
| C | `individuals/{ind}/ip_events/ip-{indUid}-{ipNumber}` (`IpEvent`) | deterministic | create if missing, else `ArrayUnion` into `misc_document_uids` | ingest.go:~255-331; medicalipdvisit.proto:9; db/schema.go:2194 |

**A: miscellaneous_documents.** `uid`; `upload_timestamp` (string); `document` (= `UploadedDocument`); `additional_metadata{ip_uid, drive_file_id, booking_id, group_name, document_received_date, modified_by, emr_id…}`; `custodian` enum EVEN/KAREXPERT/MEMBER (medical_data.proto:662; Karexpert writer sets KAREXPERT, kx webhook discharge_summary.go:~120).
**UploadedDocument** (document_upload.proto, `UploadedDocument`): `uid`, `name`, `upload_uri`, `thumbnail_uri`, `upload_timestamp`, `last_status{status ACTIVE|DELETED|DRAFT, timestamp}`, `history[]`, `classification{types[{type}], timestamp, service_uids[]}`, `md5`, `ip_uid`, `is_ingested`, `is_hospital_uploaded`, `is_partial`.
**B: all_documents.** `uid, sha (sha256 of the file bytes), source=MISCELLANEOUS_DOCUMENT, source_uid=A.uid, member_uid, account_uid, individual_uid, uploaded_document, document_types[], digital_values_extracted=false, source_path`. A doc with empty `sha` is silently dropped (upsert_all_documents.go `convertDocuments`).
**Enums.** `MedicalDocumentType.Value` (document_upload.proto): UNKNOWN0 LAB_REPORT1 RADIOLOGY_REPORT2 DIAGNOSTIC_REPORT3 PRESCRIPTION4 DISCHARGE_SUMMARY5 INVOICE6 INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES7 OUTPATIENT_PROGRESS_NOTES8 RADIOLOGY_IMAGES9 OTHER10 DOCTOR_NOTES11 MISC_IMAGES12 … LAB_REPORTS20 DIAGNOSTIC_IMAGE21 … CLAIM_FORM25 … PATIENT_CHART31 CONSENT_FORM32 VITAL_FORM33 PAN_CARD34 TC_DOCS35 … CARDIOLOGY37 PROCEDURE_REPORT38. `TC_DOCS` is a calendar-event (teleconsult) type, not for scans (evenutil/documents.go:~205).
**Timestamps** are strings: `timeutil.Now().String()` for instants (exact format UNVERIFIED), `YYYY-MM-DD` for admission/discharge dates (readers branch on `len > 10`: emr_patient_history_ipd.go:~255).

## 2. GCS and the pointer
| Item | Value | Citation |
|---|---|---|
| Bucket | `<project>-app-data` (`gcloud.AppData`) | gcloud/bucket.go:18,46 |
| Path (ingest) | `members/{individualUid}/drive_ingestion/{visitId}/{uid}.pdf` (note: `members/` prefix holds the *individual* uid here) | ingest.go:~372 |
| Path (Karexpert DS) | `members/{memberUid}/discharge_summary/{base}.pdf` | karexpert/webhook/discharge_summary.go:~110 |
| Pointer | `document.upload_uri` = `obj.URL(ctx)`; also `all_documents.uploaded_document.upload_uri` | ingest.go:~380; bucket.go:28-36 |
**Constraint:** the hook computes sha256 with a plain unauthenticated `http.Get(upload_uri)` (60 s timeout) (evenutil/documents.go GetDocumentSHA256FromUrl; upsert_documents_txn.go:97). If the URL is not fetchable by that call, B is never created. Whether `obj.URL` is public or signed in prod: UNVERIFIED. We must verify with one test object before bulk load.

## 3. How readers find the files
| Reader | Query / path | Uses | Citation |
|---|---|---|---|
| Pulse patient page → `GetPatientHistory` | `AnyIdToMemberDoc(uid)` → individual; `all_documents WHERE individual_uid==X`; then `ip_events` ALL for the individual | member → individual, then ip_events | pulse_server/get_patient_history.go; riskprofile/patient_history.go:28-70 |
| IPD card | per ip_event, fetch each `misc_document_uids[i]` from `miscellaneous_documents`; keep `last_status==ACTIVE`; skip empty `upload_uri`; group by `classification.types[].type` | event shows only if ≥1 misc doc resolves | medical/emr_patient_history_ipd.go:177-250; medicalutil/medical_document.go:106 |
| Ordering and title | timestamp = `admission_date` → `discharge_date` → `created_at`; name = `ip_uid`; events with the same normalised ip_uid are merged | | emr_patient_history_ipd.go:~255-280; patient_history.go:~95-140 |
| Pulse UI | `DocumentViewer.tsx` renders `IPD` events as the `IpdClaim` card, tab label from `icd_codes` | ICD codes optional | next-web/pulse/ui/.../DocumentViewer.tsx |
| `all_documents` consumers | docclassify list/extraction tools: `document_types array-contains`, `uploaded_document.upload_timestamp desc`, `digital_values_extracted` | | docclassify/list_documents.go:~140; firestore_indexes.txt (even-prod) lines 9-16 |
**Patient tie:** UHID folder name → `IndividualFromIndividualKxUhid("UHID-<UPPER>")` → individual → member via `evenutil.MemberFromIndividualUid` (ingest.go:~110-115, 154). So the key is the Karexpert UHID (`individual.kx_uhid`), then individual uid + member uid. **Admission tie:** string `ip_uid` on doc + ip_event id `ip-{indUid}-{ipNumber}`; no hospital/encounter foreign key exists. **Hospital:** no hospital field on A, B or C (UNVERIFIED for other protos). **Indexes:** reads above are by id, `All()` or `individual_uid ==`; existing composite `individual_uid asc + upload_timestamp asc` covers B (firestore_indexes.txt:15). No new index needed. **Chart:** I found no reader of `miscellaneous_documents`, `ip_events` or `all_documents` in `next-web/chart` (chart uses its own `chart_*` collections, e.g. `chart_diagnostic_report`; see `.claude/knowledge/health-form-report-uploads.md`). Chart visibility of scans is UNVERIFIED and likely needs a separate chart-side feature.

## 4. Minimum fields, and free extras
**Must fill (else invisible or dropped):** A: `uid`, `upload_timestamp`, `document.{uid(=A.uid), name, upload_uri, upload_timestamp, last_status{ACTIVE,ts}, classification.types[0].type, ip_uid}`, `additional_metadata.ip_uid`. B: `sha` (via the hook or our own `UpsertDocuments`-equivalent), `individual_uid`, `member_uid`, `account_uid`, `source`, `source_uid`, `document_types`. C: `uid, individual_uid, membership_id, ip_uid, uhid, created_at, misc_document_uids ⊇ A.uid`, and `ipd_details.hospitalization_details.{uid, admission_date, discharge_date, is_still_hospitalized=false, requested_at}` so the card sorts by real dates, not scan time.
**Use the same ip normalisation as Karexpert** (`strip spaces, -, /; upper`, discharge_summary.go:~160), not ingest.go's (`-` only), or our ip_event will not merge with the HIS-created one. Rule confirmed only for Karexpert encounters; UNVERIFIED for MRD visit ids.
**Free to add (no reader effect):** `document.name` (free text; use `<form_code>_<page-range>.pdf`), `md5`, `thumbnail_uri`, `additional_metadata.{group_name, document_received_date, modified_by, emr_id}`, `classification.service_uids`, `is_ingested`. Fields outside the proto are UNVERIFIED (proto decode may reject or drop them), so put our form_code, hash and page range in `name` and `group_name`, or ship a proto PR first. Use `drive_file_id` only if it is stable per scan (ingest dedupes on it, ingest.go:~159), or look up by `uid`.

## 5. Taxonomy mapping (catalogue v1.3.1: 154 forms, `pulse_class` column)
The catalogue's `pulse_class` already equals enum names, so map 1:1 and keep the finer `form_code` in `name`/`group_name`:
| pulse_class (forms) | MedicalDocumentType | Note |
|---|---|---|
| PATIENT_CHART (95) | PATIENT_CHART 31 | ingest.go keyword rule does the same |
| CONSENT_FORM (24) | CONSENT_FORM 32 | |
| LAB_REPORTS (11), RADIOLOGY_REPORTS (7), DIAGNOSTIC_REPORT (6) | LAB_REPORTS 20, RADIOLOGY_REPORTS 19, DIAGNOSTIC_REPORT 3 | Singular LAB_REPORT 1 / RADIOLOGY_REPORT 2 also exist (they route to hcu/radiology booking collections via the Pulse upload tool, not to misc docs) |
| INVOICE (5) | INVOICE 6 | |
| DISCHARGE_SUMMARY (1) | DISCHARGE_SUMMARY 5 | Also set `hospitalization_details.discharge_summary_documents` (ingest.go:~296) |
| MISC_IMAGES (5), NOT_A_FORM_TITLE | MISC_IMAGES 12 / OTHER 10 | |
Optional finer types we could use (suggestion, unchecked against Pulse rendering): progress/doctor notes → 7 or 11, vitals charts → 33, procedure notes → 38, claim forms → 25. Do not use TC_DOCS 35 or PRESCRIPTION 4 (both trigger other pipelines: follow_ups.go, prescriptions).
**Side effect to check before writing:** B starts `digital_values_extracted=false`, so docclassify/ML extraction will queue every scan (cost). Karexpert hooks also react to some types (karexperteven/send_document.go:~40 lists TC_DOCS etc.). Confirm with Even before bulk load.
