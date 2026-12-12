"""Review queue: records for every file the pipeline does not file automatically, and the human decisions on them.
Layout in gs://clinical-infra-mrd-drive-mirror (the mirror bucket):
  review/<hospital>/<sha256>.json              one record per file (records.py)
  review/<hospital>/index/<batch>.csv          per-batch index (records.py)
  review/pages/<sha256>/<n>.jpg                page images the review screen shows
  review/decisions/<ts>-<id>.jsonl             append-only decisions (decisions.py); each write is a new object, never rewritten"""
