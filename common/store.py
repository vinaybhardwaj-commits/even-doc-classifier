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

    def head(self, key, n=16):
        return self.get_bytes(key)[:n]

    def sha256_head(self, key, n=16):
        b = self.get_bytes(key)
        return hashlib.sha256(b).hexdigest(), b[:n]

    def copy(self, src, dst):
        """Copy within the bucket; never overwrites an existing destination. Returns True if copied."""
        with self._lock:
            if self.exists(dst):
                return False
            o = self.data[(self.bucket, src)]
            self.data[(self.bucket, dst)] = {**o, "gen": 1}
            return True

    def resumable_session(self, key, content_type, size, origin):
        if self.exists(key):
            raise PreconditionFailed(key)       # mirrors if_generation_match=0
        uri = f"fake://{self.bucket}/{key}?s={len(self.sessions)}"
        self.sessions[uri] = {"key": key, "size": size, "origin": origin}
        return uri

    def signed_url(self, key, minutes=15):
        if not self.exists(key): raise KeyError(key)
        return f"https://signed.example.test/{self.bucket}/{key}?exp={minutes}"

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

    def head(self, key, n=16):
        return self.b.blob(key).download_as_bytes(start=0, end=n - 1)

    def sha256_head(self, key, n=16):
        h, head = hashlib.sha256(), b""
        with self.b.blob(key).open("rb", chunk_size=8 << 20) as fh:
            while True:
                c = fh.read(8 << 20)
                if not c:
                    break
                if not head:
                    head = c[:n]
                h.update(c)
        return h.hexdigest(), head

    def copy(self, src, dst):
        from google.api_core.exceptions import PreconditionFailed as PF
        try:
            self.b.copy_blob(self.b.blob(src), self.b, dst, if_generation_match=0)
            return True
        except PF:
            return False

    def signed_url(self, key, minutes=15):
        """V4 GET URL. On Cloud Run there is no private key: sign through IAM with the service account's own token (needs Token Creator on itself)."""
        import datetime, google.auth
        from google.auth.transport.requests import Request
        creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        kw = {}
        if not getattr(creds, "signer", None) or not hasattr(creds, "sign_bytes") or getattr(creds, "service_account_email", "") == "default":
            creds.refresh(Request()); kw = {"service_account_email": creds.service_account_email, "access_token": creds.token}
        return self.b.blob(key).generate_signed_url(version="v4", expiration=datetime.timedelta(minutes=minutes), method="GET", **kw)

    def resumable_session(self, key, content_type, size, origin):
        return self.b.blob(key).create_resumable_upload_session(content_type=content_type, size=size, origin=origin, if_generation_match=0)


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
