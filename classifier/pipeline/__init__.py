"""One resumable, memory-safe batch pipeline: fetch -> route -> titles -> tier -> panel -> escalate -> assemble -> novelty -> key.
See docs/PIPELINE.md. Run: python -m classifier.pipeline run --batch-dir DIR --manifest M.jsonl"""
import os, sys

_CLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _CLS not in sys.path: sys.path.insert(0, _CLS)   # the existing modules import each other as top-level (title_map, v3_readers, ...)
_ROOT = os.path.dirname(_CLS)
if _ROOT not in sys.path: sys.path.insert(0, _ROOT)
