"""Resolver configuration: weights and thresholds live in weights.json (or a file passed with --config)."""
import json, os

DEFAULT_PATH = os.path.join(os.path.dirname(__file__), "weights.json")


def load(path=None, **overrides):
    with open(path or DEFAULT_PATH) as f:
        cfg = json.load(f)
    cfg["w"] = dict(cfg["w"])
    w_over = overrides.pop("w", None)
    cfg.update(overrides)
    if w_over: cfg["w"].update(w_over)
    return cfg


# What the 11 Dec linking run did beyond the reviewed defaults. Used by run-batch / sheet / replay; every key is looser than
# the reviewed default but no looser than that run (v4 sheet).
BATCH_PROFILE = {"family": True, "r4_name_date": True, "reread_pages": 6, "admission_single_no_date": True, "r4_max_candidates": 4}


def load_batch(path=None, **overrides):
    return load(path, **{**BATCH_PROFILE, **overrides})
