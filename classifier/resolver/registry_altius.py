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
FIELDS = ["individual_id", "kx_uhid", "old_kx_uhids", "name", "alt_names", "gender", "age", "dob", "hospital_uid"]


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
            "hospital_uid": hospital_uid}


def convert(src, dst, hospital_uid=EHBR_UID):
    n_in = n_out = n_nodob = 0
    with open(src, newline="") as f, open(dst, "w", newline="") as g:
        w = csv.DictWriter(g, FIELDS)
        w.writeheader()
        for r in csv.DictReader(f):
            n_in += 1
            row = convert_row(r, hospital_uid)
            if row is None:
                continue
            n_out += 1
            n_nodob += not row["dob"]
            w.writerow(row)
    return {"rows_in": n_in, "rows_out": n_out, "without_dob": n_nodob}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m classifier.resolver.registry_altius")
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--hospital-uid", default=EHBR_UID)
    a = ap.parse_args(argv)
    print(json.dumps(convert(a.src, a.out, a.hospital_uid)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
