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
BATCH_PROFILE = {"newborn_in_mother_chart": True, "family": True, "r4_name_date": True, "reread_pages": 6, "admission_single_no_date": True, "r4_max_candidates": 4, "name_fuzzy_v5": True, "family_v5": True, "restore_rules": True}


def load_batch(path=None, **overrides):
    return load(path, **{**BATCH_PROFILE, **overrides})


# EHBR (Altius) profile: the batch profile plus relaxed page-mix rules (see evidence._relaxed_conflicts).
EHBR_PROFILE = {**BATCH_PROFILE, "relaxed_conflicts": True, "restore_rules": False}      # restore rules are the EHRC drop audit: folder UHIDs are not EHBR case folders


def load_ehbr(path=None, **overrides):
    return load(path, **{**EHBR_PROFILE, **overrides})


# Named profiles: the single source of truth for what run-batch and the pipeline's resolve stage run with.
PROFILES = {"batch": BATCH_PROFILE, "reviewed": {}, "ehbr": EHBR_PROFILE}
DEFAULT_PROFILE = "batch"


def load_profile(name=DEFAULT_PROFILE, path=None):
    if name not in PROFILES: raise ValueError(f"unknown resolver profile {name!r}; choose from {sorted(PROFILES)}")
    return load(path, **PROFILES[name])


def profile_info(name, cfg):
    """{name, hash}: hash of the effective config (weights + thresholds + profile keys), so a changed weights.json shows too."""
    import hashlib
    return {"name": name, "hash": hashlib.sha256(json.dumps(cfg, sort_keys=True, default=str).encode()).hexdigest()[:16]}
