# MedGemma-MRD round plan (V approved 14 Dec 2026: verified labels, one goal per round, fixed keys, automatic promotion)

Rules for every round
1. One job per round. Data, prompt and target change only for that job; everything else stays as the last promoted version.
2. Train only on verified labels (`medgemma/cycle/verify.py`): a label is kept only when a source independent of the teacher models confirms it (KX, the printed-title rule, a /review decision, document continuation, ink-checked blank votes, Even DDI / CDMSS vocabularies, or two teachers agreeing on text). Teacher-only labels are left out.
3. Fixed keys: EHRC blind 200, EHBR blind v2 200, kn100 + Kannada holdout, OCR-200. Never trained on (exclusion list, hard stop). They do not change between rounds.
4. Promotion is automatic when the round passes its bar on the fixed keys and on the at-volume check; paid models stay as fallback; every version kept in R2 (rollback = registry change).
5. Budget: $50 per round, $100 per month of Modal GPU. A round that would cross the month cap stops before launch and is reported.

| Round | Single job | Verified training data | Scored on | Bar to promote | On pass | On fail |
|---|---|---|---|---|---|---|
| P1 (no training) | Every page type, read with the best existing adapter (6-26b reader, 7-26b for forms) | none (evaluation only) | every backlog page Sonnet/Opus already read, scored against verified labels at volume, per hospital and page type | within 1 point of the paid model now serving that page type (Sonnet, or Opus for handwriting/Kannada) | that page type moves to MedGemma at once, paid model as fallback | gap recorded on the card; the round order below targets the biggest gaps |
| R8 | Form classifier: form, blank, title | title_rule, review, continuation, title-masked copies of titled pages, ink-checked blank | EHRC 200 + EHBR v2 200 | acc-when-answered >= panel on untitled pages per hospital; UNSURE <= 20%; blank recall >= panel; no >1 pt drop on any slice | replaces the 7-model panel on untitled pages (panel on UNSURE) | panel stays; R8b targets only the worst slice |
| R9 | Patient identity: UHID, name, IP number, age, sex, admission/discharge dates | identity fields verified against KX (beats a teacher wherever a teacher misread) | identity fields of both keys, verified against KX | field accuracy >= Sonnet - 1 pt per hospital; patient-number error below Sonnet | identity read by MedGemma (linker still validates every link) | Sonnet stays |
| R10 | Printed-page and outside-report fields (only for the types P1 did not promote) | fields verified by KX, Even DDI, CDMSS lab definitions; text where Opus and Sonnet agree | OCR-200 + key pages of those types | within 1 point of Sonnet | as P1 | Sonnet stays |
| R11 | Handwriting reading | Opus reads of the handwritten backlog, kept only where fields verify (KX / DDI / CDMSS) or review corrected | key handwritten pages | within 1 point of Opus | handwriting read by MedGemma | Opus stays |
| R12 | Kannada reading | Opus reads of the Kannada backlog (real Drive scans), verified fields + review corrections | kn100 + holdout | Kannada CER within 1 point of Opus | Kannada read by MedGemma | Opus stays |
| R13 | Chart tables (vitals, intake/output, medication charts) | verified fields from table pages (DDI terms, KX dates) | key chart pages | within 1 point of Sonnet | tables read by MedGemma | Sonnet stays |

Order: production value first, then where verified labels beat the teachers most (re-ordered after each measurement).
