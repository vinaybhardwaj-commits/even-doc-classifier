"""Batch and manifest logic. Pure functions over a store; no HTTP here."""
import base64, os, re, secrets, datetime as dt
from common.store import update_json

MAX_BYTES = 1 << 30
TYPES = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png", "image/tiff": "tif"}
EXT_TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "tif": "image/tiff", "tiff": "image/tiff"}
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
BATCH_RE = re.compile(r"^B\d{8}-[A-Z2-7]{6}$")
MIRROR_BUCKET = "clinical-infra-mrd-drive-mirror"


class Reject(Exception):
    def __init__(self, status, msg):
        self.status, self.msg = status, msg


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_batch_id(today=None):
    d = (today or dt.datetime.now(dt.timezone.utc)).strftime("%Y%m%d")
    return f"B{d}-" + base64.b32encode(secrets.token_bytes(4)).decode()[:6]


def mkey(batch):
    return f"inbox/batches/{batch}/manifest.json"


def file_kind(name, content_type):
    """Return (ext, content_type) for an allowed file, else raise Reject."""
    ext = os.path.splitext(name or "")[1].lower().lstrip(".")
    ct = (content_type or "").lower()
    if ct in TYPES:
        return TYPES[ct], ct
    if (not ct or ct == "application/octet-stream") and ext in EXT_TYPES:
        ct = EXT_TYPES[ext]
        return TYPES[ct], ct
    raise Reject(400, "This file type is not allowed. Please upload PDF, JPEG, PNG or TIFF files only.")


def create_batch(store, user, site=None, note=None):
    bid = new_batch_id()
    m = {"batch_id": bid, "operator": user["email"], "site": site or user["site"], "note": (note or "")[:200],
         "opened_at": now(), "closed_at": None, "files": []}
    store.put_json(mkey(bid), m, if_generation=0)
    return m


def get_batch(store, bid):
    if not BATCH_RE.match(bid or ""):
        raise Reject(404, "Batch not found.")
    m = store.get_json(mkey(bid))
    if not m:
        raise Reject(404, "Batch not found.")
    return m


def can_see(user, m):
    return user["role"] in ("reviewer", "admin") or m["operator"] == user["email"]


def list_batches(store, user, mine=True, limit=20):
    out = []
    for k in reversed(store.list("inbox/batches/")):
        if not k.endswith("/manifest.json"):
            continue
        m = store.get_json(k)
        if m and ((not mine and user["role"] in ("reviewer", "admin")) or m["operator"] == user["email"]):
            out.append(summarise(m))
            if len(out) >= limit:
                break
    out.sort(key=lambda s: s["opened_at"], reverse=True)
    return out


def summarise(m):
    c = {"received": 0, "duplicate": 0, "processed": 0, "needs_attention": 0}
    for f in m["files"]:
        s = f["status"]
        if s == "duplicate":
            c["duplicate"] += 1
        elif s in ("received", "queued"):
            c["received"] += 1
        elif s == "processed":
            c["received"] += 1; c["processed"] += 1
        elif s in ("needs_attention", "failed"):
            c["received"] += 1; c["needs_attention"] += 1
    return {"batch_id": m["batch_id"], "operator": m["operator"], "site": m["site"], "note": m.get("note", ""),
            "opened_at": m["opened_at"], "closed_at": m["closed_at"], "files_total": len(m["files"]), **c}


def register_file(store, bid, body, origin):
    """Duplicate check, then open a resumable session. Returns dict for the API."""
    sha = (body.get("sha256") or "").lower()
    if not SHA_RE.match(sha):
        raise Reject(400, "The file fingerprint is not valid. Please reload the page and try again.")
    size = body.get("bytes")
    if not isinstance(size, int) or size <= 0:
        raise Reject(400, "This file is empty.")
    if size > MAX_BYTES:
        raise Reject(400, "This file is larger than 1 GB and cannot be uploaded.")
    ext, ct = file_kind(body.get("name"), body.get("content_type"))
    name = (body.get("name") or "file")[:200]
    key = f"inbox/objects/{sha}.{ext}"
    state = {}

    def fn(m):
        if m is None:
            raise Reject(404, "Batch not found.")
        if m["closed_at"]:
            raise Reject(409, "This batch is already finished. Please start a new batch.")
        prior = next((f for f in m["files"] if f["sha256"] == sha), None)
        if prior:
            state["dup_in_batch"] = True
            return m
        dup = any(store.exists(f"inbox/objects/{sha}.{e}") for e in set(TYPES.values())) or store.other(MIRROR_BUCKET).exists(f"objects/{sha}.pdf")
        state["dup"] = dup
        m["files"].append({"sha256": sha, "original_name": name, "bytes": size, "content_type": ct, "ext": ext,
                           "uploaded_at": now() if dup else None, "status": "duplicate" if dup else "uploading"})
        return m
    update_json(store, mkey(bid), fn)
    if state.get("dup_in_batch"):
        return {"duplicate": True, "same_batch": True}
    if state["dup"]:
        return {"duplicate": True}
    uri = store.resumable_session(key, ct, size, origin)
    return {"duplicate": False, "session_uri": uri, "object": key}


def file_done(store, bid, sha, queue_item=True):
    sha = (sha or "").lower()
    if not SHA_RE.match(sha):
        raise Reject(400, "The file fingerprint is not valid.")
    result = {}

    def fn(m):
        if m is None:
            raise Reject(404, "Batch not found.")
        f = next((x for x in m["files"] if x["sha256"] == sha), None)
        if not f:
            raise Reject(404, "File not found in this batch.")
        if f["status"] in ("received", "queued", "processed", "duplicate"):
            result["status"] = f["status"]
            return m
        key = f"inbox/objects/{sha}.{f['ext']}"
        meta = store.meta(key)
        if not meta or meta["size"] != f["bytes"]:
            raise Reject(409, "The upload did not finish correctly. Please retry this file.")
        f.update(status="received", uploaded_at=now(), md5=meta.get("md5"), crc32c=meta.get("crc32c"))
        result["status"] = "received"
        return m
    update_json(store, mkey(bid), fn)
    if queue_item and result["status"] == "received":
        store.put_json(f"work/queue/{bid}/{sha}.json", {"batch_id": bid, "sha256": sha, "queued_at": now()})
    return result


def close_batch(store, bid):
    def fn(m):
        if m is None:
            raise Reject(404, "Batch not found.")
        if not m["closed_at"]:
            m["closed_at"] = now()
        return m
    return update_json(store, mkey(bid), fn)
