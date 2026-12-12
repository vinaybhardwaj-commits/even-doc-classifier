"""Where review files live. A spec is a local directory or gs://bucket/prefix; GCS imports only when used."""
import os


def _split(spec):
    b, _, p = spec[5:].partition("/")
    return b, p


def load_decisions(spec):
    """-> list of decisions (ts order) from every *.jsonl under a local dir or gs:// prefix."""
    from .decisions import load_dir, read_lines
    if not spec.startswith("gs://"): return load_dir(spec)
    from google.cloud import storage
    bucket, prefix = _split(spec)
    c = storage.Client(project="clinical-infra")
    return read_lines(b.download_as_text() for b in c.list_blobs(bucket, prefix=prefix) if b.name.endswith(".jsonl"))


class LocalSink:
    """Writes review files under a directory (tests, dry runs)."""
    def __init__(self, root): self.root = root
    def put(self, key, data, content_type="application/json"):
        p = os.path.join(self.root, key); os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(data if isinstance(data, bytes) else data.encode())
    def exists(self, key): return os.path.exists(os.path.join(self.root, key))


class GcsSink:
    def __init__(self, bucket, project="clinical-infra"):
        from google.cloud import storage
        self.b = storage.Client(project=project).bucket(bucket)
    def put(self, key, data, content_type="application/json"): self.b.blob(key).upload_from_string(data, content_type=content_type)
    def exists(self, key): return self.b.blob(key).exists()
