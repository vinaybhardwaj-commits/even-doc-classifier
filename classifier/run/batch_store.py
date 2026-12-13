"""Object stores for the batch runner: GcsStore (production) and LocalStore (tests / local end-to-end). Same tiny interface, keys are plain '/' paths.
StageMarkers: one small json per finished stage, written AFTER that stage's files were synced, so a marker always means "stage done and its output is in the store"."""
import json, os, time
from concurrent.futures import ThreadPoolExecutor


class LocalStore:
    def __init__(self, root): self.root = root
    def _p(self, key):
        if ".." in key.split("/"): raise ValueError(f"bad key {key!r}")
        return os.path.join(self.root, *key.split("/"))
    def get(self, key):
        try:
            with open(self._p(key), "rb") as f: return f.read()
        except OSError: return None
    def put(self, key, data, content_type=None):
        p = self._p(key); os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "wb") as f: f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        os.replace(tmp, p)
    def exists(self, key): return os.path.isfile(self._p(key))
    def put_if_absent(self, key, data):
        """-> True if created, False if the key already existed (create-only; used for the batch lock)."""
        p = self._p(key); os.makedirs(os.path.dirname(p), exist_ok=True)
        try:
            with open(p, "xb") as f: f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
            return True
        except FileExistsError: return False
    def delete(self, key):
        try: os.remove(self._p(key)); return True
        except OSError: return False
    def list(self, prefix):
        base = self._p(prefix.rstrip("/")) if prefix.rstrip("/") else self.root
        out = []
        for d, _, fs in os.walk(base):
            for f in fs:
                if not f.endswith(".tmp"): out.append(os.path.relpath(os.path.join(d, f), self.root).replace(os.sep, "/"))
        return sorted(k for k in out if k.startswith(prefix))
    def download(self, key, dest):
        data = self.get(key)
        if data is None: raise FileNotFoundError(key)
        os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
        with open(dest + ".part", "wb") as f: f.write(data)
        os.replace(dest + ".part", dest)
    def upload(self, key, src, content_type=None):
        with open(src, "rb") as f: self.put(key, f.read())


class GcsStore:
    def __init__(self, bucket, project="clinical-infra"):
        from google.cloud import storage
        self.bucket_name, self.b = bucket, storage.Client(project=project).bucket(bucket)
    def get(self, key):
        from google.api_core.exceptions import NotFound
        try: return self.b.blob(key).download_as_bytes()
        except NotFound: return None
    def put(self, key, data, content_type=None):
        self.b.blob(key).upload_from_string(data if isinstance(data, (bytes, str)) else bytes(data), content_type=content_type or "application/octet-stream")
    def exists(self, key): return self.b.blob(key).exists()
    def put_if_absent(self, key, data):
        from google.api_core.exceptions import PreconditionFailed
        try: self.b.blob(key).upload_from_string(data if isinstance(data, (bytes, str)) else bytes(data), content_type="application/json", if_generation_match=0); return True
        except PreconditionFailed: return False
    def delete(self, key):
        from google.api_core.exceptions import NotFound
        try: self.b.blob(key).delete(); return True
        except NotFound: return False
    def list(self, prefix): return sorted(bl.name for bl in self.b.client.list_blobs(self.b, prefix=prefix))
    def download(self, key, dest):
        os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
        self.b.blob(key).download_to_filename(dest + ".part"); os.replace(dest + ".part", dest)
    def upload(self, key, src, content_type=None): self.b.blob(key).upload_from_filename(src, content_type=content_type)


def sync_up(store, local_dir, prefix, skip=lambda rel: False, threads=16, delete_stale=False):
    """Upload every file under local_dir to <prefix>/<rel>. -> number uploaded. delete_stale removes store keys under prefix that no longer exist locally."""
    rels = []
    for d, _, fs in os.walk(local_dir):
        for f in fs:
            rel = os.path.relpath(os.path.join(d, f), local_dir).replace(os.sep, "/")
            if not f.endswith((".tmp", ".part")) and not skip(rel): rels.append(rel)
    with ThreadPoolExecutor(threads) as ex: list(ex.map(lambda r: store.upload(f"{prefix}{r}", os.path.join(local_dir, r)), rels))
    if delete_stale:
        have = {f"{prefix}{r}" for r in rels}
        for k in store.list(prefix):
            if k not in have: store.delete(k)
    return len(rels)


def sync_down(store, prefix, local_dir, threads=16):
    keys = store.list(prefix)
    def one(k):
        dest = os.path.join(local_dir, *k[len(prefix):].split("/"))
        store.download(k, dest)
    with ThreadPoolExecutor(threads) as ex: list(ex.map(one, keys))
    return len(keys)


class StageMarkers:
    """<prefix>/<stage>.json = {"stage", "at", "info"}. get -> dict or None; clear_from(stage, order) removes that stage's marker and every later one (for --force)."""
    def __init__(self, store, prefix): self.store, self.prefix = store, prefix.rstrip("/") + "/"
    def get(self, stage):
        raw = self.store.get(self.prefix + stage + ".json")
        try: return json.loads(raw) if raw else None
        except ValueError: return None
    def set(self, stage, info=None):
        self.store.put(self.prefix + stage + ".json", json.dumps({"stage": stage, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "info": info or {}}, sort_keys=True), "application/json")
    def clear_from(self, stage, order):
        for s in order[order.index(stage):]: self.store.delete(self.prefix + s + ".json")
