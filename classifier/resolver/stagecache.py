"""Append-only JSONL cache keyed by file sha256, one file per stage (issuer / opus / gemini). A re-run, a resumed run and
the offline replay all read answers from here instead of calling a model."""
import json, os, threading


class StageCache:
    def __init__(self, path, key="sha256"):
        self.path, self.key, self.d, self._lk = path, key, {}, threading.Lock()
        if path and os.path.exists(path):
            for l in open(path):
                try:
                    j = json.loads(l); self.d[j[key]] = j
                except (ValueError, KeyError): pass

    def get(self, k): return self.d.get(k)

    def put(self, k, j):
        j = {**j, self.key: k}
        with self._lk:
            self.d[k] = j
            if self.path:
                os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
                with open(self.path, "a") as f: f.write(json.dumps(j, ensure_ascii=False) + "\n")
