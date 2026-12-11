# Learning log

Rulings and findings that change how the resolver behaves. Counts only: no names, numbers or identifiers.

## 2026-12-11: newborn pages belong in the mother's chart (clinical ruling, both hospitals)

Ruling (Dr Bhardwaj, binding): during a DELIVERY admission the newborn's pages belong in the MOTHER's chart. A baby gets its own chart only for
care after that (postnatal wellness checks, later illness).

Implementation (`classifier/resolver/newborn.py`, config key `newborn_in_mother_chart`, on in the `batch` and `ehbr` profiles = EHRC and EHBR;
off in `reviewed`/defaults): a page whose patient is "Baby of / B/O / Baby / newborn of <name>" does not block linking to a candidate mother when
(a) <name> agrees with the mother's registry name (>= 2 tokens on both sides) and (b) the page is dated within her admission (KX admission..discharge,
+-1 day; for Altius pre-KX the file's own admission dates = range of the dates on the file's non-baby pages) or, when the page has no date, the
baby's age on the page is <= 28 days. Such files carry the flag `newborn_in_mother_chart`; the page's age/sex are not the mother's, and "Baby of X" counts as
the mother's name X. A baby page outside that window (e.g. a 7-month-old) is untouched and still blocks as a different patient. Path B applies the same
rule to the folder patient's pages.

Finding on the first EHBR run (1,669 paths, 132 files with a "baby of" page): the rule moved 0 files from unlinked to linked. 88 of the files sit in folders
whose AH number is not in the registry (no mother to attach to); in the 44 files with a registered folder patient, 207 baby pages name a parent with fewer than 2
tokens (first name only or none), 82 name a parent who differs from the folder patient and 2 fail the window. Only 3 files pass the rule (2 already linked at R1,
flagged). The R1 floor rule never consulted the baby gate (only R2 and family do), so a mother file whose own page is the best page links regardless, as before.
Open question for the clinician: accept a first-name-only parent ("Baby of Meena") when the folder is the mother's AH number and the dates fit.
