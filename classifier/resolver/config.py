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
