"""Batch and manifest logic. Pure functions over a store; no HTTP here."""
import base64, hashlib, os, re, secrets, datetime as dt
from mrdcommon.store import update_json, PreconditionFailed

MAX_BYTES = 1 << 30
TYPES = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png", "image/tiff": "tif"}
EXT_TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "tif": "image/tiff", "tiff": "image/tiff"}
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
BATCH_RE = re.compile(r"^B\d{8}-[A-Z2-7]{6}$")
MIRROR_BUCKET = "clinical-infra-mrd-drive-mirror"


BUSY_MSG = "The same file is being finished by another upload. Please try again in 10 minutes."


class Reject(Exception):
    def __init__(self, status, msg, busy=False):
        self.status, self.msg, self.busy = status, msg, busy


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


def magic_ok(ext, head):
    if ext == "pdf":
        return head.startswith(b"%PDF-")
    if ext == "jpg":
        return head.startswith(b"\xff\xd8\xff")
    if ext == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == "tif":
        return head[:4] in (b"II*\x00", b"MM\x00*")
    return False


def _marker_ts(m):
    return m["opened_at"].replace("-", "").replace(":", "")


def op_prefix(email):
    return "inbox/index/operator/" + hashlib.sha1(email.lower().encode()).hexdigest()[:16] + "/"


def create_batch(store, user, site=None, note=None):
    bid = new_batch_id()
    m = {"batch_id": bid, "operator": user["email"], "site": site or user["site"], "note": (note or "")[:200],
         "opened_at": now(), "closed_at": None, "files": []}
    store.put_json(mkey(bid), m, if_generation=0)
    name = f"{_marker_ts(m)}-{bid}"                      # index markers: listing never has to read every manifest
    store.put_bytes(op_prefix(user["email"]) + name, b"")
    store.put_bytes("inbox/index/all/" + name, b"")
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
    prefix = op_prefix(user["email"]) if (mine or user["role"] not in ("reviewer", "admin")) else "inbox/index/all/"
    out = []
    for k in reversed(store.list(prefix)[-limit:]):
        m = store.get_json(mkey(k.rsplit("/", 1)[1].split("-", 1)[1]))
        if m:
            out.append(summarise(m))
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
        elif s in ("needs_attention", "failed") or (s == "uploading" and m["closed_at"]):
            c["received"] += 1; c["needs_attention"] += 1
    return {"batch_id": m["batch_id"], "operator": m["operator"], "site": m["site"], "note": m.get("note", ""),
            "opened_at": m["opened_at"], "closed_at": m["closed_at"], "files_total": len(m["files"]), **c}


def register_file(store, bid, body, origin):
    """Duplicate check, then open a resumable session into a per-attempt staging key (promoted only after the server verifies the bytes)."""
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
    src_path = clean_source_path(body.get("source_path"))
    state = {}

    def fn(m):
        if m is None:
            raise Reject(404, "Batch not found.")
        if m["closed_at"]:
            raise Reject(409, "This batch is already finished. Please start a new batch.")
        prior = next((f for f in m["files"] if f["sha256"] == sha), None)
        if prior and prior["status"] != "uploading":
            state["dup_in_batch"] = True
            return m
        if not prior:
            dup = (store.get_json(f"inbox/claims/{sha}.json") or {}).get("promoted") is True or store.other(MIRROR_BUCKET).exists(f"objects/{sha}.pdf")
            state["dup"] = dup
            prior = {"sha256": sha, "original_name": name, "bytes": size, "content_type": ct, "ext": ext,
                     "uploaded_at": now() if dup else None, "status": "duplicate" if dup else "uploading"}
            if src_path:
                prior["source_path"] = src_path          # provenance only
            m["files"].append(prior)
            if dup:
                return m
        prior.update(bytes=size, content_type=ct, ext=ext)          # a retry re-opens the session (new staging key)
        prior["incoming"] = f"inbox/incoming/{bid}/{sha}-{secrets.token_hex(4)}.{ext}"
        prior.setdefault("attempts", []).append({"key": prior["incoming"], "at": now()})   # staging is never deleted; archive rule sweeps these
        state["key"] = prior["incoming"]
        return m
    update_json(store, mkey(bid), fn)
    if state.get("dup_in_batch"):
        return {"duplicate": True, "same_batch": True}
    if state.get("dup"):
        return {"duplicate": True}
    uri = store.resumable_session(state["key"], ct, size, origin)
    return {"duplicate": False, "session_uri": uri, "object": state["key"]}


def clean_source_path(v):
    """Relative path on the scan drive. PROVENANCE ONLY: never an input to identity, linking or classification (V's ruling)."""
    if not isinstance(v, str):
        return None
    v = "".join(c for c in v if c >= " " and c != "\x7f").strip()[:500]
    return v or None


KNOWN_MAX = 200


def known_shas(store, shas):
    """Which of these sha256 ids this hospital's bucket already holds (promoted claim, or in the drive mirror). Read-only."""
    if not isinstance(shas, list) or len(shas) > KNOWN_MAX:
        raise Reject(400, f"Please check at most {KNOWN_MAX} files at a time.")
    out, seen = [], set()
    for s in shas:
        s = s.lower() if isinstance(s, str) else ""
        if not SHA_RE.match(s):
            raise Reject(400, "The file fingerprint is not valid. Please reload the page and try again.")
        if s in seen:
            continue
        seen.add(s)
        if (store.get_json(f"inbox/claims/{s}.json") or {}).get("promoted") is True or store.other(MIRROR_BUCKET).exists(f"objects/{s}.pdf"):
            out.append(s)
    return out


def claim_stale(doc, minutes=None):
    """An unpromoted claim older than CLAIM_STALE_MINUTES (default 10) may be taken over. A claim with no timestamp counts as stale."""
    minutes = float(os.environ.get("CLAIM_STALE_MINUTES", "10")) if minutes is None else minutes
    try:
        at = dt.datetime.strptime(doc["claimed_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except (KeyError, ValueError, TypeError):
        return True
    return (dt.datetime.now(dt.timezone.utc) - at).total_seconds() > minutes * 60


def claim_and_promote(store, bid, sha, src, final):
    """Exactly one batch wins per sha. Returns "won", "duplicate" (another batch promoted it) or "busy" (another batch holds an
    unpromoted claim that is not stale yet: the caller retries later, nothing is lost).
    The claim is a generation-matched record: create, or take over a STALE unpromoted claim, copy (create-only), then finalize
    promoted=true on the generation we hold. A concurrent takeover or finalize changes the generation, so the slower side fails its CAS."""
    key = f"inbox/claims/{sha}.json"

    def other_outcome():
        d, _ = store.get_json_gen(key)
        return "duplicate" if d and d.get("promoted") else "busy"
    try:
        store.put_json(key, {"batch_id": bid, "promoted": False, "claimed_at": now()}, if_generation=0)
    except PreconditionFailed:
        pass
    doc, gen = store.get_json_gen(key)
    if doc["batch_id"] != bid:
        if doc.get("promoted"):
            return "duplicate"
        if not claim_stale(doc):
            return "busy"
        try:
            store.put_json(key, {"batch_id": bid, "promoted": False, "claimed_at": now(), "took_over_from": doc["batch_id"]}, if_generation=gen)
        except PreconditionFailed:
            return other_outcome()
        doc, gen = store.get_json_gen(key)
        if doc["batch_id"] != bid:
            return other_outcome()
    elif doc.get("promoted"):
        return "won"                                      # retry of a done that already won
    store.copy(src, final)
    try:
        store.put_json(key, {**doc, "promoted": True, "promoted_at": now()}, if_generation=gen)
    except PreconditionFailed:
        return other_outcome()                            # taken over while we were copying
    return "won"


def file_done(store, bid, sha, queue_item=True):
    """Verify the uploaded bytes on the server (size, file signature, SHA-256 against the claimed id), then promote to inbox/objects/.
    Same-sha race across batches: the first to claim the sidecar wins; the loser is marked duplicate and is not queued."""
    sha = (sha or "").lower()
    if not SHA_RE.match(sha):
        raise Reject(400, "The file fingerprint is not valid.")
    m = store.get_json(mkey(bid))
    f = next((x for x in (m or {}).get("files", []) if x["sha256"] == sha), None)
    if not f:
        raise Reject(404, "File not found in this batch.")
    if not _pending(f):
        return {"status": f["status"]}
    inc = f.get("incoming")
    meta = store.meta(inc) if inc else None
    if not meta or meta["size"] != f["bytes"]:
        raise Reject(409, "The upload did not finish correctly. Please retry this file.")
    if not magic_ok(f["ext"], store.head(inc)):                 # cheap check first, before hashing up to 1 GB
        raise Reject(400, "This file is not a valid PDF, JPEG, PNG or TIFF.")
    if store.sha256_head(inc)[0] != sha:
        raise Reject(409, "The uploaded file does not match what was selected. Please retry this file.")
    outcome = claim_and_promote(store, bid, sha, inc, f"inbox/objects/{sha}.{f['ext']}")
    if outcome == "busy":
        raise Reject(409, BUSY_MSG, busy=True)
    won = outcome == "won"
    state = {}

    def fn(cur):
        x = next(y for y in cur["files"] if y["sha256"] == sha)
        state["status"] = x["status"]
        if _pending(x):
            state["closed"] = bool(cur["closed_at"])
            x.pop("closed_incomplete", None)
            if won:
                x.update(status="received", uploaded_at=now(), md5=meta.get("md5"), crc32c=meta.get("crc32c"))
            else:
                x.update(status="duplicate", uploaded_at=now())
            state["status"] = x["status"]
            state["moved"] = True
        return cur
    update_json(store, mkey(bid), fn)
    if queue_item and state.get("moved") and state["status"] == "received":
        store.put_json(f"work/queue/{bid}/{sha}.json", {"batch_id": bid, "sha256": sha, "queued_at": now()})
    late = bool(state.get("moved") and state["status"] == "received" and state.get("closed"))
    return {"status": state["status"], **({"late": True} if late else {})}   # late: promoted on an already closed batch, intake must be started


def _pending(f):
    """Still waiting for its bytes: uploading, or marked failed when its batch closed before it finished (its staged bytes may still be promoted)."""
    return f["status"] == "uploading" or (f["status"] == "failed" and f.get("closed_incomplete") is True)


def close_batch(store, bid):
    """Returns (manifest, newly_closed)."""
    state = {}

    def fn(m):
        if m is None:
            raise Reject(404, "Batch not found.")
        state["new"] = not m["closed_at"]
        if state["new"]:
            m["closed_at"] = now()
            for f in m["files"]:
                if f["status"] == "uploading":              # never completed: failed, not stuck in uploading
                    f.update(status="failed", closed_incomplete=True)
        return m
    return update_json(store, mkey(bid), fn), state["new"]
