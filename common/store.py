"""Object store abstraction: GCS in production, in-memory fake for tests and local runs.
Nothing here ever deletes an object (spec: no hard deletes)."""
import json, hashlib, threading


class PreconditionFailed(Exception):
    pass


class MemoryStore:
    """In-memory GCS fake. Buckets are keyed by name; a store is bound to one default bucket."""
    _lock = threading.RLock()

    def __init__(self, bucket="clinical-infra-mrd-inbox", shared=None):
        self.bucket = bucket
        self.data = shared if shared is not None else {}   # (bucket,key) -> dict(bytes, gen, content_type)
        self.sessions = {}

    def other(self, bucket):
        return MemoryStore(bucket, self.data)

    def exists(self, key):
        return (self.bucket, key) in self.data

    def meta(self, key):
        o = self.data.get((self.bucket, key))
        if not o:
            return None
        b = o["bytes"]
        return {"size": len(b), "md5": hashlib.md5(b).hexdigest(), "crc32c": None, "generation": o["gen"]}

    def get_bytes(self, key):
        o = self.data.get((self.bucket, key))
        if not o:
            raise KeyError(key)
        return o["bytes"]

    def get_json(self, key, default=None):
        o = self.data.get((self.bucket, key))
        return json.loads(o["bytes"]) if o else default

    def get_json_gen(self, key):
        o = self.data.get((self.bucket, key))
        return (json.loads(o["bytes"]), o["gen"]) if o else (None, 0)

    def put_bytes(self, key, b, content_type="application/octet-stream", if_generation=None):
        with self._lock:
            cur = self.data.get((self.bucket, key))
            if if_generation is not None and (cur["gen"] if cur else 0) != if_generation:
                raise PreconditionFailed(key)
            self.data[(self.bucket, key)] = {"bytes": b, "gen": (cur["gen"] + 1) if cur else 1, "content_type": content_type}

    def put_json(self, key, obj, if_generation=None):
        self.put_bytes(key, json.dumps(obj, indent=1, sort_keys=True).encode(), "application/json", if_generation)

    def list(self, prefix):
        return sorted(k for (b, k) in self.data if b == self.bucket and k.startswith(prefix))

    def resumable_session(self, key, content_type, size, origin):
        uri = f"fake://{self.bucket}/{key}?s={len(self.sessions)}"
        self.sessions[uri] = {"key": key, "size": size, "origin": origin}
        return uri

    def fake_put(self, uri, b):
        """Test helper standing in for the browser PUTting to the session URI."""
        s = self.sessions[uri]
        self.put_bytes(s["key"], b)


class GcsStore:
    def __init__(self, bucket="clinical-infra-mrd-inbox", project="clinical-infra", client=None):
        from google.cloud import storage
        self.client = client or storage.Client(project=project)
        self.bucket = bucket
        self.b = self.client.bucket(bucket)

    def other(self, bucket):
        return GcsStore(bucket, client=self.client)

    def exists(self, key):
        return self.b.blob(key).exists()

    def meta(self, key):
        bl = self.b.get_blob(key)
        if not bl:
            return None
        return {"size": bl.size, "md5": bl.md5_hash, "crc32c": bl.crc32c, "generation": bl.generation}

    def get_bytes(self, key):
        return self.b.blob(key).download_as_bytes()

    def get_json(self, key, default=None):
        return self.get_json_gen(key)[0] if self.exists(key) else default

    def get_json_gen(self, key):
        bl = self.b.get_blob(key)
        if not bl:
            return None, 0
        return json.loads(bl.download_as_bytes()), bl.generation

    def put_bytes(self, key, b, content_type="application/octet-stream", if_generation=None):
        from google.api_core.exceptions import PreconditionFailed as PF
        try:
            self.b.blob(key).upload_from_string(b, content_type=content_type, if_generation_match=if_generation)
        except PF as e:
            raise PreconditionFailed(key) from e

    def put_json(self, key, obj, if_generation=None):
        self.put_bytes(key, json.dumps(obj, indent=1, sort_keys=True).encode(), "application/json", if_generation)

    def list(self, prefix):
        return sorted(b.name for b in self.client.list_blobs(self.bucket, prefix=prefix))

    def resumable_session(self, key, content_type, size, origin):
        return self.b.blob(key).create_resumable_upload_session(content_type=content_type, size=size, origin=origin)


def update_json(store, key, fn, tries=8):
    """Read-modify-write with generation precondition (optimistic concurrency)."""
    for _ in range(tries):
        cur, gen = store.get_json_gen(key)
        new = fn(cur)
        try:
            store.put_json(key, new, if_generation=gen)
            return new
        except PreconditionFailed:
            continue
    raise RuntimeError("update_json: too much contention")
