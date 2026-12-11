"""Builds the three Firestore documents (and the app-data object key) the Even contract requires for one scan: docs/filing/EVEN-CONTRACT.md,
docs/filing/even_scan_doc.schema.json. A = miscellaneous_documents, B = all_documents, C = ip_events (create-or-ArrayUnion).
Our provenance goes only into A.additional_metadata (one JSON string under `mrd_scan`: a string survives both a string-map and a Struct field). UNVERIFIED items are listed in docs/filing/README.md."""
import csv, datetime, hashlib, json, os, re
from . import filing_types

APP_BUCKET_DEFAULT = "<project>-app-data"           # contract: <project>-app-data; the real name is supplied with --filing-app-bucket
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


def get_uid_from_string(s): return uid_of("GetUidFromString", s)


def go_time(dt=None):
    """timeutil.Now().String() (contract: exact format UNVERIFIED): Go's Time.String() layout, UTC."""
    dt = dt or datetime.datetime.now(datetime.timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M:%S.%f") + "000 +0000 UTC"


class UidMap:
    """kx_uhid -> {individual_uid, member_uid, account_uid, membership_id}. From a CSV (--filing-uid-map); synthetic ids only for a local dry run."""
    COLS = ("kx_uhid", "individual_uid", "member_uid", "account_uid", "membership_id")

    def __init__(self, rows=(), synthetic=False):
        self.m, self.synthetic = {}, synthetic
        for r in rows:
            k = (r.get("kx_uhid") or "").strip().upper()
            if k and all((r.get(c) or "").strip() for c in self.COLS[1:]): self.m[k] = {c: r[c].strip() for c in self.COLS[1:]}

    @classmethod
    def load(cls, path, synthetic=False):
        if not path: return cls(synthetic=synthetic)
        with open(path, newline="", encoding="utf-8") as f: return cls(list(csv.DictReader(f)), synthetic)

    def get(self, kx_uhid):
        k = (kx_uhid or "").strip().upper()
        if k in self.m: return self.m[k]
        if self.synthetic and k:
            h = uid_of("dryrun", k, n=12)
            return {"individual_uid": f"dry-ind-{h}", "member_uid": f"dry-mem-{h}", "account_uid": f"dry-acc-{h}", "membership_id": f"dry-mship-{h}"}
        return None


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


def build(prov, ids, ip_uid, has_event, adm_date, dis_date, pdf, ts, app_bucket, hospital):
    """prov: our provenance dict; ids: UidMap entry. -> (A, B, event|None, object_key). A/B/event are schema-valid Even documents (data only)."""
    uid = uid_of("mrd-scan", prov["doc_id"])
    obj = f"members/{ids['individual_uid']}/mrd_scans/{ip_uid or 'noip'}/{uid}.pdf"
    ptype = filing_types.type_of(prov["form"].get("lexicon_class")) if prov["form"].get("code") else "OTHER"
    typ = {"type": ptype} if prov["form"].get("code") else {"type": "OTHER", "other_text": "UNLABELLED"}
    doc = {"uid": uid, "name": prov["canonical_name"], "upload_uri": f"https://storage.googleapis.com/{app_bucket}/{obj}", "upload_timestamp": ts,
           "last_status": {"status": "ACTIVE", "timestamp": ts}, "classification": {"types": [typ], "timestamp": ts}, "md5": hashlib.md5(pdf).hexdigest(), "ip_uid": ip_uid}
    meta = {"ip_uid": ip_uid, "drive_file_id": prov["doc_id"], "group_name": prov["form"].get("code") or "UNLABELLED", "modified_by": MODIFIED_BY, PROV_KEY: provenance_string(prov)}
    if prov.get("doc_date"): meta["document_received_date"] = prov["doc_date"]
    A = {"uid": uid, "upload_timestamp": ts, "document": doc, "custodian": "EVEN", "additional_metadata": meta}
    uid2 = get_uid_from_string(uid + uid)
    B = {"uid": uid2, "sha": hashlib.sha256(pdf).hexdigest(), "source": "MISCELLANEOUS_DOCUMENT", "source_uid": uid, "member_uid": ids["member_uid"], "account_uid": ids["account_uid"],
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
def wrap_B(B): return {"path": f"all_documents/{B['uid']}", "write": "upsert", "data": B}
def wrap_C(e): return {"path": f"individuals/{e['individual_uid']}/ip_events/{e['uid']}", "write": "create_if_missing_else_array_union", "array_union": {"misc_document_uids": e["misc_document_uids"]}, "data": e}


def validators():
    """-> {'A','B','C'} callables doc -> [error messages], from the contract schema; None when jsonschema is missing."""
    try:
        import jsonschema
        with open(SCHEMA_PATH, encoding="utf-8") as f: root = json.load(f)
    except Exception:
        return None
    def mk(name):
        sch = {"$schema": "http://json-schema.org/draft-07/schema#", "$defs": root["$defs"], "properties": root["properties"], "$ref": f"#/properties/{name}"}
        v = jsonschema.validators.validator_for(sch)(sch)
        return lambda d: [e.message[:200] for e in v.iter_errors(d)][:5]
    return {"A": mk("miscellaneous_document"), "B": mk("all_document"), "C": mk("ip_event")}
