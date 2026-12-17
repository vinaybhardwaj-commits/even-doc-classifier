"""Score page_v1 outputs against the blind lane keys. usage: score_r5.py [pipeline | <model_out.jsonl>]
Fixed in round 6: (1) the blind keys (teach/out_18, out_19) carry NO form_code, so form is scored against OUR pipeline labels (blind_keys_r5_OURS...), reported as
agreement on decided pages (not accuracy: the reference is our own pipeline) plus UNSURE rate; (2) identity is bucketed per field into right / empty (abstain) / WRONG / unparsed,
with the wrong-value rate (WRONG / (right+WRONG)) as the headline, and phantom ids (model gives an id the key does not have); (3) parse failures and token-cap pages are reported.
pipeline = our existing labels as the prediction: form agreement is trivially 1.0 there; use it only for blank recall and as a sanity check."""
import os, sys, json, re, collections
R = os.path.expanduser("~/rcr")
def J(p):
    for l in open(p, errors="ignore"):
        l = l.strip()
        if l.startswith("{"):
            try: yield json.loads(l)
            except Exception: pass
norm = lambda s: re.sub(r"[^a-z0-9]", "", str(s if s is not None else "").lower())
def key(n): return {r["page_id"]: r for r in J(f"{R}/teach/out_{n}.jsonl")}
ours = json.load(open(R + "/medgemma/r4/blind_keys_r5_OURS_do_not_show_lanes.json"))
def same(f, pv, kv): return norm(pv) == norm(kv) or (f == "patient_name" and len(norm(kv)) > 3 and norm(kv) in norm(pv))
def score(pred, K, name):
    n = unparsed = capped = 0; form = collections.Counter(); blank = collections.Counter(); idc = {f: collections.Counter() for f in ("uhid", "ip_no", "patient_name")}; phantom = collections.Counter()
    for i, k in K.items():
        p = pred.get(i)
        if p is None: continue
        n += 1; capped += p.get("finish") == "length"
        ok = p.get("form_code") is not None
        if not ok: unparsed += 1
        o = ours.get(i)
        if o and ok:
            if p["form_code"] == "UNSURE": form["unsure"] += 1
            elif o.get("form_code") and o["form_code"] != "UNSURE": form["decided"] += 1; form["agree"] += p["form_code"] == o["form_code"]
            if o.get("blank") and p.get("blank") is not None: blank["true"] += 1; blank["caught"] += bool(p["blank"])
        ki, pi = k.get("identity") or {}, p.get("identity") or {}
        for f in idc:
            kf = "ip_number" if f == "ip_no" else f
            kv = ki.get(kf) or ki.get(f); pv = pi.get(f)
            if kv:
                idc[f]["right" if ok and pv and same(f, pv, kv) else ("unparsed" if not ok else ("empty" if not pv else "WRONG"))] += 1
            elif ok and pv: phantom[f] += 1
    print(f"{name}: n={n} unparsed={unparsed} at_token_cap={capped}")
    d = form["decided"]; print(f"  form vs OUR labels: agree {form['agree']}/{d} = {form['agree'] / max(d, 1):.3f} on decided pages, model UNSURE {form['unsure']}  (agreement with our pipeline, not accuracy)")
    print(f"  blank recall (ours-true blanks): {blank['caught']}/{blank['true']}")
    for f, c in idc.items():
        t = c["right"] + c["WRONG"]
        if sum(c.values()): print(f"  identity {f}: right {c['right']} empty {c['empty']} WRONG {c['WRONG']} unparsed {c['unparsed']}  wrong-rate when answered {c['WRONG'] / max(t, 1):.3f}  phantom ids {phantom[f]}")
if __name__ == "__main__":
    for tag, n in (("EHRC key2", "18"), ("EHBR key", "19")):
        K = key(n)
        if sys.argv[1] == "pipeline": score({i: dict(form_code=v["form_code"], blank=v.get("blank"), identity={}) for i, v in ours.items()}, K, f"pipeline vs blind {tag}")
        else: score({r["id"]: r for r in J(sys.argv[1])}, K, f"model vs blind {tag}")
