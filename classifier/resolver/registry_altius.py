"""Altius (EHBR) individuals export -> resolver registry CSV.

python -m classifier.resolver.registry_altius --in altius_individuals.csv --out reg_ehbr.csv

Input columns: _id, kx_uhid, first_name, last_name, display_name, dob, gender, old (postgres-style {a,b} or JSON list).
Output columns: individual_id, kx_uhid, old_kx_uhids (JSON list), name, alt_names (JSON list), gender, age, dob, hospital_uid.
`age` is left empty on purpose: the resolver computes age from `dob` at the DOCUMENT date (Registry reads `dob`), so a
snapshot age (which would be as of today, years after an Altius-era scan) is never compared.
Every AH UHID (kx_uhid and old) is written in the canonical AHyyyy/nnnnnn form; other UHIDs are normalised the usual way.
"""
import argparse, csv, json, sys
from ..identity import normalize as N
from ..identity.match import _as_list

EHBR_UID = N.HOSPITALS["EHBR"][0]
FIELDS = ["individual_id", "kx_uhid", "old_kx_uhids", "name", "alt_names", "gender", "age", "dob", "hospital_uid", "mobiles", "ec_mobile", "cg_mobile"]


def _uhid(raw):
    return N.normalize_uhid(raw) or str(raw or "").strip().upper()


def convert_row(r, hospital_uid=EHBR_UID):
    """-> registry row dict, or None when the row has no _id (never invent identities)."""
    iid = str(r.get("_id") or r.get("individual_id") or "").strip()
    if not iid:
        return None
    kx = _uhid(r.get("kx_uhid")) if str(r.get("kx_uhid") or "").strip() else ""
    old = sorted({_uhid(x) for x in _as_list(r.get("old")) if str(x).strip()} - {kx, ""})
    full = " ".join(x for x in (str(r.get("first_name") or "").strip(), str(r.get("last_name") or "").strip()) if x)
    disp = " ".join(str(r.get("display_name") or "").split())
    name = full or disp
    alt = [disp] if disp and disp.lower() != name.lower() else []
    dob = N.parse_date(r.get("dob"))
    return {"individual_id": iid, "kx_uhid": kx, "old_kx_uhids": json.dumps(old), "name": name, "alt_names": json.dumps(alt),
            "gender": str(r.get("gender") or "").strip()[:1].upper(), "age": "", "dob": dob.isoformat() if dob else "",
            "hospital_uid": hospital_uid, "mobiles": json.dumps(N.parse_mobiles(r.get("mobiles"))),
            "ec_mobile": ",".join(N.parse_mobiles(r.get("ec_mobile"))), "cg_mobile": ",".join(N.parse_mobiles(r.get("cg_mobile")))}


def load_contacts(path):
    """Orchestrator export (individual_uid, kx_uhid, dob, mobiles {array}, ec_mobile, cg_mobile) -> {individual_uid: row}. Rows with no
    mobile and no dob are skipped."""
    out = {}
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            if str(r.get("mobiles") or "").strip("{} ") or str(r.get("dob") or "").strip(): out[str(r.get("individual_uid") or "").strip()] = r
    return out


def convert(src, dst, hospital_uid=EHBR_UID, contacts=None):
    """contacts: load_contacts() result; it fills mobiles / ec_mobile / cg_mobile (and dob when the individuals export has none)."""
    n_in = n_out = n_nodob = 0
    with open(src, newline="") as f, open(dst, "w", newline="") as g:
        w = csv.DictWriter(g, FIELDS)
        w.writeheader()
        for r in csv.DictReader(f):
            n_in += 1
            c = (contacts or {}).get(str(r.get("_id") or r.get("individual_id") or "").strip())
            if c: r = {**r, "mobiles": c.get("mobiles"), "ec_mobile": c.get("ec_mobile"), "cg_mobile": c.get("cg_mobile"), "dob": r.get("dob") or c.get("dob")}
            row = convert_row(r, hospital_uid)
            if row is None:
                continue
            n_out += 1
            n_nodob += not row["dob"]
            w.writerow(row)
    return {"rows_in": n_in, "rows_out": n_out, "without_dob": n_nodob}


def merge_contacts(reg_csv, contacts_csv, out_csv):
    """Add mobiles / ec_mobile / cg_mobile / contact_dob (matching only: the age rules keep using dob) from the contacts export to a resolver registry csv. Joined on
    individual_id = individual_uid, else on kx_uhid. -> counts."""
    by_uid, by_kx = {}, {}
    with open(contacts_csv, newline="") as f:
        for r in csv.DictReader(f):
            if not (str(r.get("mobiles") or "").strip("{} ") or str(r.get("dob") or "").strip()): continue
            by_uid[str(r.get("individual_uid") or "").strip()] = r
            if r.get("kx_uhid"): by_kx.setdefault(str(r["kx_uhid"]).strip().upper(), r)
    n = hit = 0
    with open(reg_csv, newline="") as f, open(out_csv, "w", newline="") as g:
        rd = csv.DictReader(f)
        cols = list(rd.fieldnames) + [c for c in ("contact_dob", "mobiles", "ec_mobile", "cg_mobile") if c not in rd.fieldnames]
        w = csv.DictWriter(g, cols); w.writeheader()
        for r in rd:
            n += 1
            c = by_uid.get(str(r.get("individual_id") or "").strip()) or by_kx.get(str(r.get("kx_uhid") or "").strip().upper())
            if c:
                hit += 1
                r = {**r, "mobiles": json.dumps(N.parse_mobiles(c.get("mobiles"))), "ec_mobile": ",".join(N.parse_mobiles(c.get("ec_mobile"))),
                     "cg_mobile": ",".join(N.parse_mobiles(c.get("cg_mobile"))), "contact_dob": (N.parse_date(c.get("dob")) or "")}
            w.writerow(r)
    return {"rows": n, "with_contacts": hit}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m classifier.resolver.registry_altius")
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--hospital-uid", default=EHBR_UID)
    ap.add_argument("--contacts", help="DOB + mobile export csv (individual_uid, dob, mobiles, ec_mobile, cg_mobile)")
    a = ap.parse_args(argv)
    print(json.dumps(convert(a.src, a.out, a.hospital_uid, load_contacts(a.contacts) if a.contacts else None)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
