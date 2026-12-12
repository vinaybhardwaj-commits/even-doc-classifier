"""Builds the three Firestore documents (and the app-data object key) the Even contract requires for one scan: docs/filing/EVEN-CONTRACT.md,
docs/filing/even_scan_doc.schema.json. A = miscellaneous_documents, B = all_documents, C = ip_events (create-or-ArrayUnion).
Our provenance goes only into A.additional_metadata (one JSON string under `mrd_scan`: a string survives both a string-map and a Struct field). UNVERIFIED items are listed in docs/filing/README.md."""
import csv, datetime, hashlib, json, os, re
from . import filing_types

PLACEHOLDER_BUCKET = "<project>-app-data"           # contract name; only ever in a local (dry-run) package, never in a GCS run
TARGET_BUCKETS = {"even-prod": "even-prod-app-data"}  # --filing-target -> default app-data bucket


def resolve_bucket(app_bucket, target, local_dir):
    """-> (bucket, is_placeholder). A GCS (apply-mode) run must name its app-data bucket (--filing-app-bucket, or --filing-target even-prod for the default
    even-prod-app-data): upload_uri has to be the real fetchable URL of that bucket, never a placeholder. A local dry run may keep the marked placeholder."""
    b = (app_bucket or "").strip() or TARGET_BUCKETS.get(target or "", "")
    if b:
        if "<" in b or ">" in b or " " in b: raise SystemExit(f"file: --filing-app-bucket {b!r} is not a bucket name")
        return b, False
    if local_dir: return PLACEHOLDER_BUCKET, True
    raise SystemExit("file: a GCS run needs the app-data bucket: pass --filing-app-bucket NAME, or --filing-target even-prod (bucket even-prod-app-data)")
PROV_KEY = "mrd_scan"
PROV_MAX = 100_000                                  # chars; the (large) extracted_fields are dropped from the string first (Firestore doc limit is 1 MiB)
MODIFIED_BY = "mrd-filing-pipeline"
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "docs", "filing", "even_scan_doc.schema.json")


def norm_ip(s):
    """Karexpert rule (contract section 4): strip spaces, '-' and '/', upper-case. IP-259 -> IP259."""
    return re.sub(r"[\s/-]+", "", str(s or "")).upper()


def uid_of(*parts, n=20):
    """Deterministic uid. The real writer uses secrets.GetRandomUid() for A and GetUidFromString(sourceUid+doc.uid) for B; both are UNVERIFIED in format,
    so ours are stable (a rerun must give the same ids) and 20 lowercase hex chars."""
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:n]


def go_time(dt=None):
    """timeutil.Now().String() (contract: exact format UNVERIFIED): Go's Time.String() layout, UTC."""
    dt = dt or datetime.datetime.now(datetime.timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M:%S.%f") + "000 +0000 UTC"


class UidMap:
    """Even ids from a CSV (--filing-uid-map: individual_uid,kx_uhid,account_uid,member_uid,membership_id; mrd_uid_map_1211.csv from db13).
    Lookup is by the resolver's individual_id when that is an individuals._id present in the map, else by kx_uhid (the resolver's individual_id is the UHID when the registry
    export carried no individuals._id). One UHID that maps to several individuals is never guessed. An individual with several member rows: the row whose account owns the
    patient's IPD history if that is determinable (it is not from our data: `ipd_owner_determinable` is recorded false), else the largest membership_id (assumed most recent).
    Synthetic ids only for a local dry run."""
    COLS = ("kx_uhid", "individual_uid", "member_uid", "account_uid", "membership_id")

    def __init__(self, rows=(), synthetic=False):
        self.by_ind, self.by_kx, self.synthetic = {}, {}, synthetic
        for r in rows:
            k, iu = (r.get("kx_uhid") or "").strip().upper(), (r.get("individual_uid") or "").strip()
            if not (k and iu and all((r.get(c) or "").strip() for c in self.COLS[2:])): continue        # a row without member/account/membership cannot be filed to
            row = {c: r[c].strip() for c in self.COLS[1:]}; row["_kx"] = k
            self.by_ind.setdefault(iu, []).append(row); self.by_kx.setdefault(k, set()).add(iu)

    @classmethod
    def load(cls, path, synthetic=False):
        if not path: return cls(synthetic=synthetic)
        with open(path, newline="", encoding="utf-8") as f: return cls(list(csv.DictReader(f)), synthetic)

    @staticmethod
    def _recency(r):
        m = r["membership_id"]; return (int(m) if m.isdigit() else -1, m)

    def resolve(self, kx_uhid, individual_id=None):
        """-> (ids dict | None, why). why: ok | synthetic | no_row | ambiguous_uhid."""
        k = (kx_uhid or "").strip().upper()
        if individual_id in self.by_ind: inds = {individual_id}
        else: inds = self.by_kx.get(k, set())
        if len(inds) > 1: return None, "ambiguous_uhid"
        if inds:
            iu = next(iter(inds)); rows = self.by_ind[iu]
            if k and any(r["_kx"] != k for r in rows): return None, "uhid_mismatch"       # the resolver's UHID is not the one the map holds for this individual
            ch = {c: v for c, v in max(rows, key=self._recency).items() if c != "_kx"}
            return {**ch, "choice": {"source": "mrd_uid_map", "candidates": len(rows), "accounts": len({r["account_uid"] for r in rows}),
                                     "chosen_by": "single_row" if len(rows) == 1 else "max_membership_id", "ipd_owner_determinable": False}}, "ok"
        if self.synthetic and k:
            h = uid_of("dryrun", k, n=12)
            return {"individual_uid": f"dry-ind-{h}", "member_uid": f"dry-mem-{h}", "account_uid": f"dry-acc-{h}", "membership_id": f"dry-mship-{h}",
                    "choice": {"source": "synthetic", "candidates": 1, "accounts": 1, "chosen_by": "synthetic", "ipd_owner_determinable": False}}, "synthetic"
        return None, "no_row"

    def get(self, kx_uhid, individual_id=None): return self.resolve(kx_uhid, individual_id)[0]


def ip_of(adm, visits_row):
    """-> (ip_uid, has_event, admission_date, discharge_date). An ip_event needs a real IP admission with dates; an ER visit, a missing visit or a
    pre-KX id gives no event: ip_uid '' and the object goes under noip (the scan is still filed, it just does not show on an IPD card)."""
    enc = adm.get("encounter_id")
    v = visits_row or {}
    if enc and str(v.get("visit_type") or "").upper() == "IP" and re.match(r"^\d{4}-\d{2}-\d{2}", str(v.get("visit_date") or "")):
        dd = str(v.get("discharge_date") or "")[:10]
        return norm_ip(enc), True, str(v["visit_date"])[:10], dd if re.match(r"^\d{4}-\d{2}-\d{2}$", dd) else None
    return "", False, None, None


def provenance_string(prov):
    p = dict(prov)
    s = json.dumps(p, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if len(s) > PROV_MAX:
        p["extracted_fields"], p["extracted_fields_dropped"] = None, True
        s = json.dumps(p, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return s


def build(prov, ids, ip_uid, has_event, adm_date, dis_date, pdf, ts, app_bucket, hospital, digests=None):
    """prov: our provenance dict; ids: UidMap entry. -> (A, B_preview, event|None, object_key). A and the event are what gets applied. B is Even's all_documents shape for AUDIT ONLY:
    Even's Firestore trigger on miscellaneous_documents writes the real B itself (uid GetUidFromString(sourceUid+doc.uid), which we do not reproduce), so a staged B would be a duplicate."""
    uid = uid_of("mrd-scan", prov["doc_id"])
    obj = f"members/{ids['individual_uid']}/mrd_scans/{ip_uid or 'noip'}/{uid}.pdf"
    ptype = filing_types.type_of(prov["form"].get("lexicon_class")) if prov["form"].get("code") else "OTHER"
    typ = {"type": ptype} if prov["form"].get("code") else {"type": "OTHER", "other_text": "UNLABELLED"}
    doc = {"uid": uid, "name": prov["canonical_name"], "upload_uri": f"https://storage.googleapis.com/{app_bucket}/{obj}", "upload_timestamp": ts,
           "last_status": {"status": "ACTIVE", "timestamp": ts}, "classification": {"types": [typ], "timestamp": ts}, "md5": digests[0] if digests else hashlib.md5(pdf).hexdigest(), "ip_uid": ip_uid}
    meta = {"ip_uid": ip_uid, "drive_file_id": prov["doc_id"], "group_name": prov["form"].get("code") or "UNLABELLED", "modified_by": MODIFIED_BY, PROV_KEY: provenance_string(prov)}
    ch = ids.get("choice")
    if ch: meta["uid_choice"] = f"{ch['chosen_by']};candidates={ch['candidates']};accounts={ch['accounts']};ipd_owner_determinable={str(ch['ipd_owner_determinable']).lower()}"
    if prov.get("doc_date"): meta["document_received_date"] = prov["doc_date"]
    A = {"uid": uid, "upload_timestamp": ts, "document": doc, "custodian": "EVEN", "additional_metadata": meta}
    B = {"uid": "preview-only-" + uid, "sha": digests[1] if digests else hashlib.sha256(pdf).hexdigest(), "source": "MISCELLANEOUS_DOCUMENT", "source_uid": uid, "member_uid": ids["member_uid"], "account_uid": ids["account_uid"],
         "individual_uid": ids["individual_uid"], "uploaded_document": doc, "document_types": [ptype if prov["form"].get("code") else "OTHER"], "digital_values_extracted": False, "source_path": obj}
    ev = None
    if has_event:
        cid = f"ip-{ids['individual_uid']}-{ip_uid}"
        ev = {"c_id": cid, "individual_uid": ids["individual_uid"], "membership_id": ids["membership_id"], "ip_uid": ip_uid, "uhid": prov["kx_uhid"], "admission_date": adm_date,
              "discharge_date": dis_date, "is_ds": ptype == "DISCHARGE_SUMMARY", "misc_uid": uid}
    return A, B, ev, obj


def event_doc(ev_rows, ds_docs, created_at):
    """One ip_event (create body) from every staged document of the event. misc_document_uids is sorted for a stable file."""
    r = ev_rows[0]
    hd = {"uid": uid_of("hospitalization", r["c_id"]), "admission_date": r["admission_date"], "is_still_hospitalized": False, "requested_at": created_at}
    if r["discharge_date"]: hd["discharge_date"] = r["discharge_date"]
    if ds_docs: hd["discharge_summary_documents"] = ds_docs
    return {"uid": r["c_id"], "individual_uid": r["individual_uid"], "membership_id": r["membership_id"], "ip_uid": r["ip_uid"], "uhid": r["uhid"], "created_at": created_at,
            "misc_document_uids": sorted({x["misc_uid"] for x in ev_rows}), "ipd_details": {"hospitalization_details": hd}}


def wrap_A(acc, mem, A): return {"path": f"accounts/{acc}/members/{mem}/miscellaneous_documents/{A['uid']}", "write": "set_overwrite_entire_document", "data": A}
def wrap_B_preview(B):
    return {"preview_only": True, "write": "PREVIEW_ONLY_NEVER_APPLY", "path": "all_documents/<uid assigned by Even's trigger on the miscellaneous_documents write>",
            "note": "audit preview of the all_documents doc Even's trigger will write from A; its uid here is a placeholder. Never apply.", "data": B}
def wrap_C(e): return {"path": f"individuals/{e['individual_uid']}/ip_events/{e['uid']}", "write": "create_if_missing_else_array_union", "array_union": {"misc_document_uids": e["misc_document_uids"]}, "data": e}


def validators():
    """-> {'A','B','C'} callables doc -> [error messages], from the contract schema. Raises when jsonschema or the schema is missing: no silent skip."""
    try:
        import jsonschema
    except ImportError as e:
        raise RuntimeError("file: the `jsonschema` package is required to validate the staged Even documents (pip install jsonschema); refusing to stage unvalidated") from e
    with open(SCHEMA_PATH, encoding="utf-8") as f: root = json.load(f)
    def mk(name):
        sch = {"$schema": "http://json-schema.org/draft-07/schema#", "$defs": root["$defs"], "properties": root["properties"], "$ref": f"#/properties/{name}"}
        v = jsonschema.validators.validator_for(sch)(sch)
        return lambda d: [e.message[:200] for e in v.iter_errors(d)][:5]
    return {"A": mk("miscellaneous_document"), "B": mk("all_document"), "C": mk("ip_event")}
