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

## Path A, EHBR profile (`config.load_ehbr`, `relaxed_conflicts: true`)

Default and batch profiles keep the strict page-mix rule. For EHBR the mixed-identity block is relaxed (`evidence._relaxed_conflicts`; the R1
floor rule's own flag_pages check is replaced by it): a differing IP/admission number is not a conflict; a UHID that is unregistered, or
registered without its owner's name beside it, is a misread. Still blocking: two different registered people each shown with their own
matching name, clashing page names, relationship-name pages. Files linked despite a strict conflict carry `relaxed_conflict_ignored`. A relationship name ('X W/O Y') takes part in the name-clash check through its patient part (X) and never switches it off for the file; a well-formed AH number that is not the file's first AH number (nor an OCR misread of it) on a page whose name AND sex differ from the first page's is a conflict. Registered as profile `ehbr` in `config.PROFILES`; the pipeline uses it by default for EHBR and runs Path B after the ladder (`resolve/pathB/`).

## Path B: folder-number anchor, page-verified

Folder level: every EHBR path is `<AH-folder>/<numeric subfolder>/<file>` (a few `<AH>/<AH>/<file>`). The TOP-level folder is the AH number (406 folders, 353 in the registry); key on `rel.split('/')[0]`, never the first two components. (`classifier/resolver/folder_anchor.py`)

Independent of the resolver ladder (Path A); run both and compare (`python -m classifier.resolver.folder_anchor ... --results-a results.jsonl`).
The AH folder number picks the candidate individual; a file links only when at least one non-relationship page name agrees with the registry name AND no other patient name (not a relationship name, not a doctor) on any page disagrees (`page_name_disagrees` blocks), no page shows another registered UHID, and on EVERY page that has them sex does not contradict and age at that page's document date is within 3 years. B never overrides an A `mixed_identity` (`b_link_refused_a_mixed_identity`). Nameless files join only
behind a name-verified sibling and the family contradiction check. A file in two anchored folders links only to the folder whose patient
matches (both/neither -> `duplicate_ambiguous`). A folder number not in the registry (`not_in_kx`) falls back to a unique AH-series
name+sex+age search. Where A and B name different patients the file is unlinked (`ab_disagree`). Where A links and B REFUSES the same file for a contradiction (age_contradiction, sex_contradiction, other_registered_uhid, name_disagrees, different_uhid_on_page) the file is unlinked (`a_b_conflict`); B answers that only mean "cannot tell" (not_in_kx, nameless, duplicate_*, page_name_disagrees) leave A's link alone. Phone is not read by identity extraction, so it is not used.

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
* 2026-12-11 (Path B, folder re-keyed on the top-level AH folder, 406 folders / 1,669 paths): A linked 236 (206 page UHID, 30 family);
  B linked 966 (B-name 952, B-search 12, B-folder 2); both agree 198, A only 38, B only 768, neither 665, A/B disagreements 0; final A+B 1,004.
  711 of B's links carry `other_page_name_disagrees` (linked on one agreeing name while another page names someone else): audit these first.
  A's `mixed_identity` (1,152): 1,051 are page-conflict files. Files containing each trigger: IP number differs between pages 736 (a chart
  spanning several admissions), garbled/unregistered UHID read 416, another registered person's UHID 354, name differs 197+ (neither name is the
  folder patient's: reading variance, relatives, doctors), 87 first page differs from folder patient; a 'Dr' name only 6. Detail: link-altius/mixed_identity_causes.txt.
* 2026-12-11 (relaxed Path A): A linked 236 -> 596 (R1 301, R2 239, FAMILY 56; 540 by page UHID); 331 carry relaxed_conflict_ignored, of which
  260 are confirmed by Path B (same patient), 0 name another patient, 71 are A-only (58 where B refuses on `other_registered_uhid`: a page
  shows another registered number without its owner's name; audit these). A/B: both agree 477, A only 119, B only 489, neither 584,
  disagreements 0, final A+B linked 1,085.
* 2026-12-11 (after the refuter's blockers; ehbr profile + Path B tightened): A linked 595 (R1 301, R2 238, FAMILY 56; 539 by page UHID);
  B linked 251 (B-name 236, B-folder 7, B-search 8). Both agree 152, A only 443, B only 99, neither 975, A/B disagreements 0, final 694/1,669.
  B unlinked: page_name_disagrees 427, age_contradiction 288 (143 files have a single contradicting page; spread both ways, not a systematic
  offset), not_in_kx 205, duplicate_ambiguous 150, name_disagrees 118, sex_contradiction 103, other_registered_uhid 91. 53 A page-links name a patient
  other than the folder's number (misfiled pages or wrong links: audit). 328 A links carry relaxed_conflict_ignored; 51 are confirmed by B, 277 are not.
* 2026-12-11 (newborn ruling, see docs/learning-log.md): 0 files move to linked on this data; 132 files have a "baby of" page, only 3 pass the ruling
  (parent named with >= 2 tokens agreeing with the folder mother and dated in her admission); 207 baby pages name a parent with < 2 tokens. Final A+B unchanged at 694.
* 2026-12-11 (final): a_b_conflict rule + newborn age checked on dated pages and never on a child's own chart. A linked 595, B 251; both agree 152, A only 302,
  B only 99, neither 975, A-only links DROPPED because B refused for a contradiction 141 (age 56, other_registered_uhid 40, name_disagrees 28, sex 17); A/B disagreements 0;
  FINAL linked 553/1,669 (was 694). A links that B refuses only with page_name_disagrees (227) are kept: adding that reason would drop them too.
* 2026-12-11 (page-name refusal narrowed): of the 227 A links B questioned only on page names, 9 are clearly another person (page_name_other_person) and are unlinked, 218 stay linked.
  A 595, B 251; both agree 152, A only 293, B only 99, neither 975, A-only links dropped 150 (age 56, other_registered_uhid 40, name_disagrees 28, sex 17, page_name_other_person 9);
  A/B disagreements 0; FINAL linked 544/1,669.
* 2026-12-12 (Fable gate fixes): (1) Path B name search REMOVED. A folder whose AH number is not in the registry links only when a page prints a different
  registered UHID whose owner agrees on name (>= 2 tokens), sex and age (rung B-page-uhid), else `not_in_kx`; a name+age+sex match alone never links (the folder's own number
  is unregistered, so a "match" is some other person issued a later number). (2) Outside-institution pages are not exempt from the identity veto: an outside page whose patient
  name shares no token with the patient AND whose age differs > 3 y (at the page date) or sex differs blocks the file, in the relaxed Path A rule and in Path B
  (`outside_page_other_person`, also a refusal in combine). Doctor/relationship names are not patient names. Result: 11 files unlinked (8 B-search, 3 with an outside page of another person);
  A 591, B 242; both agree 151, A only 291, B only 91, neither 987; A/B disagreements 0; FINAL linked 533/1,669 (was 544).
