# EHBR (Even Hospital Brigade Road; formerly Altius Hospital)

Hospital uid `F8jrPHlVTWsvNtB1Iz0k`. Counts only on this page: no names, numbers or identifiers.

## The Altius UHID convention

Altius-era patients ARE in Even's records. The Altius number is the KX UHID, stored in db13 `individuals.kx_uhid` as

    AHYYYY/NNNNNN      YYYY = Indian financial year as two consecutive years (2122 = FY21-22), then "/", then a 6-digit zero-padded sequence

Scans, folder names and vendors write it many ways: `AH2122-000417`, `AH2122_417`, `ah2122 417`, `AH2122000417`,
`AH21-22/417`. The resolver now canonicalises every such read (`classifier/identity/normalize.py: normalize_uhid` /
`canonical_ah`) before it looks anything up:

* separators `- _ / .`, spaces or none between `AH`, FY and sequence; lowercase; letter `O` -> `0` inside the digits only;
* the second FY year must be the first + 1 (mod 100). If not, the read is returned verbatim in upper case, never "repaired";
* sequence 1-6 digits (leading zeros stripped, re-padded to 6); a 7+ digit sequence is not canonical (verbatim).
* `UHID-######` handling is unchanged. Old AH numbers in `old_kx_uhids` are canonicalised the same way.

Near-miss (OCR confusion) matching works on the canonical form: edits apply to the 6-digit sequence only, the FY must match
exactly (`uhid.near_misses`, `uhid.equivalent`). Same table and budget as `UHID-`.

## Path B: folder-number anchor, page-verified (`classifier/resolver/folder_anchor.py`)

Independent of the resolver ladder (Path A); run both and compare (`python -m classifier.resolver.folder_anchor ... --results-a results.jsonl`).
The AH folder number picks the candidate individual; a file links only when a non-relationship page name agrees with the registry name,
no page shows another registered UHID, sex does not contradict and age at the document date is within 3 years. Nameless files join only
behind a name-verified sibling and the family contradiction check. A file in two anchored folders links only to the folder whose patient
matches (both/neither -> `duplicate_ambiguous`). A folder number not in the registry (`not_in_kx`) falls back to a unique AH-series
name+sex+age search. Where A and B name different patients the file is unlinked (`ab_disagree`). Phone is not read by identity extraction, so it is not used.

## Letterhead

Pages from the Altius era print "Altius Hospital(s)" (HBR Layout, Bengaluru), never "Even" or "EHBR". `normalize_hospital` therefore
treats "altius" as an Even alias that maps to EHBR (`EVEN_ALIASES`). Without it every Altius-era page is an outside document and
nothing links (first run: 0 of 1,669 linked; with the alias: 237).

## Sources and registry

* `individuals` export for AH patients (30.6k individuals; every row has a dob; 9.3k carry old UHIDs; 8 AH UHIDs are shared by
  two individuals and stay ambiguous). Convert with
  `python -m classifier.resolver.registry_altius --in altius_individuals.csv --out reg_ehbr.csv`.
* The adapter writes `dob` and leaves `age` empty. `Registry` reads `dob` and the resolver compares the page age with the age
  AT THE DOCUMENT DATE (tolerance +-2 years, `dob_age_tolerance`), never today's age. A page with no document date skips the age
  comparison.
* KX admissions/discharge summaries for AH patients are 2025-26 only (a few hundred). Altius-era (2021-23) admissions are not in KX.
  `kx_patient_registrations` starts mid-2025: never use it alone to look an Altius patient up.

## Linking rules for AH patients

* Patient-level link = page AH UHID canonical-exact, or a confusion near-miss confirmed by name. Name agreement is required,
  sex must not contradict, age must not contradict by more than 2 years at the document date (hard blocks `ah_sex_contradiction`,
  `ah_age_contradiction`, applied to R1 and R2 alike).
* No KX visit is NOT a reason to refuse: the admission is recorded as `admission_match_by = pre_kx_altius` (flag `pre_kx_altius`),
  and an IP number on the page is not penalised when it is not found (Altius numbered its own IPs). For a near-miss the agreeing
  name stands in for the visit-date corroboration the other hospitals need.
* The folder name is a hint only. Folder-family linking is unchanged and still needs a page-linked sibling and no contradiction.

## Case folders (406 EHBR folders, named like the UHID)

292 are AH2122, 114 are AH2223. After canonicalisation 353 match an individual exactly; 53 are sequence gaps (the patient was
never migrated). The registry is dense, so every gap has a 1-digit neighbour: a folder near-miss means nothing and must never
be used to pick a patient.

## Pitfalls

* Hyphen vs slash: folders and scans use `-`, db13 uses `/`. Compare canonical forms (or `folders.hint_matches`, which ignores punctuation).
* Padding: `AH2122-417` and `AH2122-000417` are the same patient; compare padded.
* Never edit the FY on an OCR doubt: a different FY is a different number series.
* A dense registry means a confusion near-miss is usually someone else; only name + sex + age make it a link.
* kx_patient_registrations / KX visits cover 2025-26 only, so absence there says nothing about an Altius-era patient.

## Learning log

* 2026-12-11: Altius number = KX UHID in `AHYYYY/NNNNNN` form (found by matching case-folder names to db13). Resolver taught the
  convention (branch altius-uhid-build); 353/406 folders resolve to an individual, 53 are gaps. Pipeline must give EHBR the
  Altius registry (`registry_altius`) rather than the KX registrations export.
* 2026-12-11 (first real run, 1,553 unique files / 1,669 paths, 456 folders, Gemini 3.5 Flash on Vertex, region `global` only): 237 files linked
  (206 by page UHID, 31 by folder family), all `pre_kx_altius`. 1,151 stay unlinked at `mixed_identity` (pages of one scan read
  different UHIDs/names), so recall is limited by page-level mixing, not by the UHID convention. In AH-named folders, page-linked
  UHIDs agree with the folder number every time (14 of 14 folders, 0 disagree).
* 2026-12-11 (Path B, same 1,669 paths): this export holds only 30 AH-named folders = 116 files, every one a byte-identical twin of a file in
  a numeric-named folder (which Path B does not cover). B linked 69 of the 116; A linked 237 overall; both agree on 23, A only 214, B only 46
  (41 of those A refused as mixed_pages), 0 A/B disagreements. Final A+B: 283 linked.
