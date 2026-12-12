"""The resolution ladder. R1 floor rule -> R2 scored match -> R3 focused re-read -> R4 adjudicator -> R5 cross-family
confirm -> R6 unresolved. Each rung records its verdict. A wrong link is worse than no link: every doubt ends at R6."""
from collections import Counter, defaultdict
from ..identity import match as M, normalize as N
from . import evidence as E, score as S, config as C, family as FM, newborn as NB
from .meter import CapReached

SCHEMA_KEYS = ("file", "patient_uhid", "individual_id", "admission_ip", "admission_match_by", "status", "rung", "score",
               "margin", "evidence", "flags")


def _ev_strings(c, limit=8):
    if not c: return []
    out = [f"{p['feature']}:{p['note'] or p['weight']}({p['weight']:+g})" for p in c["parts"]][:limit]
    return [f"cand {c['uhid']} score={c['score']}"] + out


def _record(file, ev, reg, cfg, rung, cand, verdicts, flags, reasons, margin=None, score=None, status="linked", cands=None):
    rec = {"file": file, "patient_uhid": None, "individual_id": None, "admission_ip": None, "admission_match_by": "none",
           "status": status, "rung": rung, "score": score, "margin": margin, "evidence": [], "flags": sorted(set(flags)),
           "reasons": reasons, "rung_verdicts": verdicts}
    if status == "linked":
        ind = reg.inds[cand["individual_id"]]
        adm = S.admission_for(ev, ind, cfg)
        rec.update(patient_uhid=ind["kx_uhid"], individual_id=ind["individual_id"], admission_ip=adm["admission_ip"],
                   admission_match_by=adm["admission_match_by"], evidence=_ev_strings(cand))
        rec["flags"] = sorted(set(rec["flags"]) | set(adm["flags"]))
    else:
        top3 = (cands or [])[:3]
        rec["evidence"] = [s for c in top3 for s in _ev_strings(c, 5)] or ["no candidates"]
    return rec


def r1(ev_row, reg, ev, relaxed=False, fuzzy_names=False):
    """Floor rule: identity.match.decide on the file's page identity. -> (verdict dict, Decision|None).
    relaxed (EHBR profile): the page-mix check is evidence.page_conflicts(relaxed) done by the caller, not identity.family.flag_pages.
    fuzzy_names: the v5 name rule (1 edit per 4+ letter token)."""
    d = M.decide(ev_row, reg.src, pages=[] if relaxed else None, fuzzy_names=fuzzy_names)
    return ({"linked": d.status == "linked", "reason": d.reason, "detail": d.detail}, d if d.status == "linked" else None)


def _hard_conflict(ev, cfg, reg):
    return E.page_conflicts(ev["pages"], cfg["near_miss_max_ops"], reg, ev["page_issuer"], relaxed=bool(cfg.get("relaxed_conflicts")))


class Resolver:
    def __init__(self, reg, cfg=None, reread=None, adjudicate=None, confirm=None, overrides=None):
        self.reg, self.cfg = reg, cfg or C.load()
        self.reread, self.adjudicate, self.confirm = reread, adjudicate, confirm
        self.overrides = overrides            # review.decisions.Overrides: human decisions beat the model (link_method=human_review)

    # ---- human review decisions (review/decisions/*.jsonl) ----
    def _split_files(self, files):
        """A file with split decisions becomes one virtual file per part; each part relinks on its own and reads only its own pages."""
        if not self.overrides: return files
        from ..review.decisions import part_ranges
        out = []
        for x in files:
            sha = x["row"].get("sha256")
            cuts = self.overrides.splits(sha) if sha else []
            if not cuts: out.append(x); continue
            pages = x["row"].get("pages") or []
            for a, b in part_ranges([p.get("page", 1) for p in pages], x.get("n_pages"), cuts):
                sub = [p for p in pages if a <= p.get("page", 1) <= b]
                row = {"sha256": sha, "pages": sub, "part_range": [a, b]}
                for k in ("hospital", "src"):
                    if x["row"].get(k) is not None and a == 1: row[k] = x["row"][k]
                if a == 1 and not pages:        # page-1 fields of an unread-pages row belong to part 1 only
                    row.update({k: v for k, v in x["row"].items() if k not in ("pages", "sha256")})
                out.append({**x, "file": f"{x['file']}#p{a}-{b}", "row": row, "part": f"p{a}-{b}", "split_of": x["file"]})
        return out

    def _key(self, f):
        sha = f["row"].get("sha256")
        return None if not sha else (f"{sha}#{f['part']}" if f.get("part") else sha)

    def _veto(self, f):
        """A link to a patient a human rejected for this file is dropped (the file stays unresolved)."""
        key = self._key(f)
        if not (self.overrides and key and f.get("link")): return
        bad = self.overrides.rejected(key)
        if bad and f["link"][1]["individual_id"] in bad:
            f["vetoed"] = f["link"][1]["individual_id"]; f["link"] = None

    def _human(self, f, rec):
        """Final say: a human link / outside decision replaces the model's record."""
        key = self._key(f)
        if not (self.overrides and key): return rec
        from ..review.apply import apply_human
        if f.get("part"): rec.update(part=f["part"], split_of=f["split_of"], sha256=f["row"]["sha256"])
        lk = self.overrides.link(key)
        adm = S.admission_for(f["ev"], self.reg.inds[lk["individual_id"]], self.cfg) if lk and lk["individual_id"] in self.reg.inds else None
        return apply_human(rec, key, self.overrides, self.reg, adm, vetoed=f.get("vetoed"))

    # ---- single-file passes ----
    def _first_pass(self, f):
        row, ev = f["row"], f["ev"]
        f["verdicts"] = {}
        f["conflict"] = bool(_hard_conflict(ev, self.cfg, self.reg))
        if not f["conflict"] and f["row"].get("reads"):          # other passes show another registered patient: never an automatic link
            own = {u for u in ev["uhids"]}
            f["conflict"] = FM.other_patient_read(list(f["row"]["reads"]) + [p for i, p in enumerate(ev["pages"][1:], 1)], own, self.reg) if own else False
        if self.cfg.get("relaxed_conflicts"):          # audit: would the strict rule have blocked this file?
            f["strict_conflict"] = bool(E.page_conflicts(ev["pages"], self.cfg["near_miss_max_ops"], self.reg, ev["page_issuer"]))
        v1, dec = r1(row, self.reg, ev, bool(self.cfg.get("relaxed_conflicts")), bool(self.cfg.get("name_fuzzy_v5"))) if not f["conflict"] else ({"linked": False, "reason": "mixed_identity"}, None)
        if dec and dec.uhid not in ev["uhids"]:
            v1, dec = {"linked": False, "reason": "external_issuer", "detail": "UHID not printed by Even"}, None
        f["cands"] = S.rank(ev, self.reg, self.cfg)
        if dec:         # Altius people have a dob (age at the document date) the R1 floor rule cannot see: their hard blocks apply here too
            c = next((c for c in f["cands"] if c["individual_id"] == dec.individual_id), None)
            if c and any(b.startswith(("ah_", "contact_")) for b in c["blocks"]):
                v1, dec = {"linked": False, "reason": "name_mismatch", "detail": c["blocks"][0]}, None
        f["verdicts"]["R1"] = v1
        f["dec"] = dec
        f["r2"] = S.r2_verdict(f["cands"], self.cfg) if not f["conflict"] else {"link": False, "reason": "mixed_identity", "top": None, "score": 0.0, "margin": 0.0}
        f["verdicts"]["R2"] = self._r2_summary(f["r2"])

    def _r2_summary(self, r):
        t = r.get("top")
        return {"linked": r["link"], "reason": r["reason"], "score": r["score"], "margin": r["margin"],
                "top_uhid": t["uhid"] if t else None, "top_individual": t["individual_id"] if t else None,
                "shared_uhid": bool(t and len(self.reg.by_uhid.get(t["uhid"], ())) > 1), "confusable_only": bool(t and not t["exact_uhid"] and not t["ip_anchor"]),
                "date_ok": bool(t and t["date_ok"]), "anchor": bool(t and t["anchor"]), "name_ok": bool(t and t["name_ok"])}

    def _cand_for_decision(self, f, dec):
        for c in f["cands"]:
            if c["individual_id"] == dec.individual_id: return c
        ind = self.reg.inds[dec.individual_id]
        return S.score_candidate(f["ev"], ind, {"uhid_exact"}, self.cfg, reg=self.reg)

    def _flags_for(self, f, cand):
        flags = []
        if cand and any(p["feature"] == "uhid" and p["note"].startswith("confusable") for p in cand["parts"]): flags.append("uhid_corrected")
        return flags

    def _try_link(self, f, siblings_ok, sib_ids):
        """R1 then R2 on current evidence. -> (rung, cand, extra) or None"""
        if f["dec"]:
            return "R1", self._cand_for_decision(f, f["dec"])
        r2 = f["r2"]
        if r2["link"]: return "R2", r2["top"]
        return None

    def resolve(self, files):
        """files: list of {file, batch, row(identity row)}. -> list of output records, scorecard dict."""
        cfg, reg = self.cfg, self.reg
        fs = []
        for x in self._split_files(files):
            ev = E.build(x["row"], cfg["unknown_issuer_is_even"])
            fs.append({"file": x["file"], "batch": x.get("batch") or "", "row": x["row"], "ev": ev, "part": x.get("part"), "split_of": x.get("split_of")})
        for f in fs: self._first_pass(f)
        # ---- pass 1 links (page evidence only) ----
        by_batch = defaultdict(list)
        for f in fs: by_batch[f["batch"]].append(f)
        for f in fs:
            f["link"] = self._try_link(f, False, ())
        folder = {}
        for b, members in by_batch.items():
            linked = [m for m in members if m["link"] and m["link"][1]["anchor"]]
            cnt = Counter(m["link"][1]["individual_id"] for m in linked)
            seen_u = {self.reg.inds[i]["kx_uhid"] for i in cnt}
            for m in members:        # a registered Even UHID printed with that person's name, linked or not, is a patient the folder holds
                if not m["conflict"]: seen_u |= FM.named_uhids(m["ev"], self.reg)
            folder[b] = {"patients": cnt, "mixed": bool(b) and len(cnt) > 1, "dates": [d for m in linked for d in m["ev"]["dates"]], "uhids_seen": seen_u}
        # ---- pass 2: siblings, R3, R4, R5 ----
        for f in fs:
            if f["link"]: continue
            fb = folder.get(f["batch"], {"patients": Counter(), "mixed": False})
            sib = set(fb["patients"]) if f["batch"] and not fb["mixed"] else set()
            if sib:
                f["cands"] = S.rank(f["ev"], reg, cfg, sib)
                if not f["conflict"]:
                    f["r2"] = S.r2_verdict(f["cands"], cfg)
                    f["verdicts"]["R2"] = self._r2_summary(f["r2"]); f["verdicts"]["R2"]["with_siblings"] = True
                    if f["r2"]["link"]: f["link"] = ("R2", f["r2"]["top"])
            if f["link"]: continue
            if not f["conflict"]: self._r3(f, sib)
            if f["link"]: continue
            if not f["conflict"]: self._r4_r5(f)
            if f["link"]: continue
            if self.cfg["family"] and not f["conflict"]: self._family(f, fb)
        for f in fs: self._veto(f)
        recs = [self._human(f, self._finish(f, folder)) for f in fs]
        return recs, self.scorecard(fs, recs, folder)

    # ---- R3 ----
    def _r3(self, f, sib):
        if self.reread is None:
            f["verdicts"]["R3"] = {"linked": False, "reason": "skipped_no_hook"}; return
        have = {p["page"] for p in f["ev"]["pages"]}
        pages = [p["page"] for i, p in enumerate(f["ev"]["pages"]) if f["ev"]["page_issuer"][i] != "other_institution" and N.normalize_uhid(p.get("uhid")) not in self.reg.known_uhids]
        rng = f["row"].get("part_range")      # a split part reads only its own pages
        if rng: pages = [n for n in pages if rng[0] <= n <= rng[1]]
        pages = pages[: self.cfg["reread_max_pages"]]
        # pages the identity row does not carry (rows often hold page 1 only) are read too, up to reread_pages in all
        lo, hi = (rng[0], rng[1]) if rng else (1, 10 ** 6)
        extra = [n for n in range(lo, lo + self.cfg["reread_pages"]) if n not in have and n <= hi][: max(0, self.cfg["reread_pages"] - len(have))]
        if not pages and not extra:
            f["verdicts"]["R3"] = {"linked": False, "reason": "no_pages_to_reread"}; return
        try: got = self.reread({"file": f["file"], "row": f["row"], "sha256": f["row"].get("sha256")}, pages + extra) or {}
        except CapReached: f["verdicts"]["R3"] = {"linked": False, "reason": "cap_reached"}; f["cap"] = True; return
        except Exception as e: self._hook_failed(e); f["verdicts"]["R3"] = {"linked": False, "reason": "hook_error:" + type(e).__name__}; return
        keep = E.FIELDS + ("issuer",)
        new = [dict(p, **{k: v for k, v in (got.get(p["page"]) or {}).items() if k in keep and v}) for p in f["ev"]["pages"]]
        for n in extra:
            g = {k: v for k, v in (got.get(n) or {}).items() if k in keep and v}
            if g: new.append({"page": n, **g})
        row = dict(f["row"], pages=new)
        f["row"], f["ev"] = row, E.build(row, self.cfg["unknown_issuer_is_even"])
        f["flags_extra"] = f.get("flags_extra", []) + ["reread"]
        saved = f["verdicts"]
        self._first_pass(f); v = f["verdicts"]; f["verdicts"] = saved
        f["cands"] = S.rank(f["ev"], self.reg, self.cfg, sib)
        f["r2"] = S.r2_verdict(f["cands"], self.cfg) if not f["conflict"] else f["r2"]
        res = self._try_link(f, False, ()) if not f["conflict"] else None
        f["verdicts"]["R3"] = {"linked": bool(res), "reason": "" if res else f["r2"]["reason"], "pages": pages + extra,
                                "R1": v["R1"]["linked"], "R2": self._r2_summary(f["r2"])}
        if res: f["link"] = ("R3", res[1])

    # ---- R4 / R5 ----
    def _r4_r5(self, f):
        nmax = self.cfg["r4_max_candidates"]
        # page-anchored (UHID / IP) candidates, or name + date inside a visit window (needs the name; never a folder alone)
        # a candidate whose name or sex disagrees with the page never goes to the models (they would be asked to overrule the registry)
        live = [c for c in f["cands"] if not c["blocks"] and c["name_label"] != "disagree" and not (f["ev"]["sex"] and c["sex_ok"] is False)
                and ((c["page_anchor"] and S.corroborated(c, self.cfg))
                or (self.cfg["r4_name_date"] and c["name_date"] and not f["ev"]["outside"]))][:nmax]
        if f["ev"]["outside"]:
            # outside document: no Even anchor of its own. It may reach R4+R5 only for a patient already linked on page
            # evidence in the same (non-mixed) folder, and only with name + age + sex + date all agreeing.
            live = [c for c in f["cands"] if not c["blocks"] and "sibling" in c["sources"] and c["name_ok"] and c["age_ok"]
                    and c["sex_ok"] and c["date_ok"]][:nmax]
        if self.adjudicate is None:
            f["verdicts"]["R4"] = {"linked": False, "reason": "skipped_no_hook"}; return
        if not live:
            f["verdicts"]["R4"] = {"linked": False, "reason": "no_candidates"}; return
        pack = self._pack(f, live)
        ctx = {"file": f["file"], "sha256": f["row"].get("sha256")}
        try: a = self._call(self.adjudicate, pack, ctx) or {}
        except CapReached: f["verdicts"]["R4"] = {"linked": False, "reason": "cap_reached"}; f["cap"] = True; return
        except Exception as e: self._hook_failed(e); f["verdicts"]["R4"] = {"linked": False, "reason": "hook_error:" + type(e).__name__}; return
        chosen = self._pick(a.get("candidate"), live)
        ok = a.get("verdict") == "same" and chosen is not None
        f["verdicts"]["R4"] = {"linked": ok, "verdict": a.get("verdict"), "candidate": a.get("candidate"), "chosen_individual": chosen["individual_id"] if chosen else None, "reason": a.get("reason", "")[:200]}
        if not ok: return
        if self.confirm is None:
            f["verdicts"]["R5"] = {"linked": False, "reason": "skipped_no_hook"}; return
        try: b = self._call(self.confirm, pack, ctx) or {}
        except CapReached: f["verdicts"]["R5"] = {"linked": False, "reason": "cap_reached"}; f["cap"] = True; return
        except Exception as e: self._hook_failed(e); f["verdicts"]["R5"] = {"linked": False, "reason": "hook_error:" + type(e).__name__}; return
        ok5 = b.get("verdict") == "same" and self._pick(b.get("candidate"), live) is chosen
        f["verdicts"]["R5"] = {"linked": ok5, "verdict": b.get("verdict"), "candidate": b.get("candidate"), "reason": b.get("reason", "")[:200]}
        if ok5: f["link"] = ("R4+R5", chosen)

    @staticmethod
    def _hook_failed(e):
        """A failing model hook leaves the file unresolved (never links) but must be loud: stderr once per error type."""
        import sys
        seen = Resolver._hook_errors
        if type(e).__name__ not in seen:
            seen.add(type(e).__name__); print(f"resolver: model hook failed ({type(e).__name__}: {str(e)[:200]}); affected files stay unresolved", file=sys.stderr)

    _hook_errors = set()

    @staticmethod
    def _call(hook, pack, ctx):
        return hook(pack["evidence"], pack["candidates"], ctx=ctx) if getattr(hook, "wants_ctx", False) else hook(pack["evidence"], pack["candidates"])

    @staticmethod
    def _pick(ref, live):
        """Resolve a model's candidate reference to one live candidate: by individual id; a bare UHID only if it is unambiguous
        (mother and baby can share a UHID)."""
        ref = str(ref or "")
        hit = [c for c in live if c["individual_id"] == ref]
        if not hit: hit = [c for c in live if c["uhid"] == ref]
        return hit[0] if len(hit) == 1 else None

    def _pack(self, f, live):
        ev = f["ev"]
        evd = {"uhids_read": ev["uhid_raw"][:6], "names_read": ev["names"][:4], "ip_numbers": ev["ips"], "age": ev["age"], "sex": ev["sex"],
               "hospital": ev["hospital_label"], "outside_document": ev["outside"], "document_dates": [d.isoformat() for d in ev["dates"]][:4]}
        cands = []
        for c in live:
            ind = self.reg.inds[c["individual_id"]]
            cands.append({"id": ind["individual_id"], "uhid": ind["kx_uhid"], "names": ind["names"][:3], "gender": ind["gender"], "age": ind["age"], "age_raw": ind.get("age_raw", ""), "gender_raw": ind.get("gender_raw", ""),
                          "visits": [{"type": v["type"], "ip": v["ip"], "start": str(v["start"] or ""), "end": str(v["end"] or "")} for v in ind["visits"][-40:]],
                          "resolver_score": c["score"]})
        return {"evidence": evd, "candidates": cands}

    # ---- folder family ----
    def _family(self, f, fb):
        v = f["verdicts"]
        fiid = next(iter(fb["patients"]), None) if fb else None
        fuhids = set(self.reg.inds[fiid]["uhids"]) if fiid else set()
        r4, r5 = v.get("R4") or {}, v.get("R5") or {}
        positive_elsewhere = (r4.get("verdict") == "same" and r4.get("chosen_individual") != fiid) or \
                             (r5.get("verdict") == "same" and str(r5.get("candidate") or "") not in fuhids | {fiid})
        v5 = bool(self.cfg.get("family_v5"))      # v5 folder-family rule has no sex check; every other reviewed gate here stays (each has its own test)
        bad_model = any(x.get("verdict") == "different" or str(x.get("reason", "")).startswith(("hook_error", "cap_reached")) or "no cached answer" in str(x.get("reason", "")) for x in (r4, r5))
        if f.get("cap") or positive_elsewhere or bad_model:
            v["FAMILY"] = {"linked": False, "reason": "model_said_different_or_unavailable"}; return
        if not f["batch"] or fb["mixed"] or len(fb["patients"]) != 1:
            f["verdicts"]["FAMILY"] = {"linked": False, "reason": "no_single_patient_folder"}; return
        iid = next(iter(fb["patients"]))
        ind = self.reg.inds[iid]
        if f["ev"]["outside"]:
            f["verdicts"]["FAMILY"] = {"linked": False, "reason": "outside_document"}; return
        if fb["uhids_seen"] - {ind["kx_uhid"], *ind["uhids"]}:
            f["verdicts"]["FAMILY"] = {"linked": False, "reason": "folder_holds_other_uhid"}; return
        cand = S.score_candidate(f["ev"], ind, {"sibling"}, self.cfg, sibling_agree=True, reg=self.reg)
        if cand["blocks"]:
            f["verdicts"]["FAMILY"] = {"linked": False, "reason": "blocked:" + cand["blocks"][0]}; return
        bad = None
        evv = NB.view(f["ev"], ind, self.cfg)
        if evv["age"] is not None and ind["age"] is not None and not cand["age_ok"]: bad = "age_mismatch"
        if not v5 and evv["sex"] and ind["gender"] in ("M", "F") and evv["sex"] != ind["gender"]: bad = bad or "sex_mismatch"
        bad = bad or FM.check(f, ind, self.reg, fb["dates"], self.cfg)
        f["verdicts"]["FAMILY"] = {"linked": bad is None, "reason": bad or ""}
        if bad is None: f["link"] = ("FAMILY", cand)

    # ---- output ----
    def _finish(self, f, folder):
        fb = folder.get(f["batch"], {"patients": Counter(), "mixed": False})
        flags = list(f.get("flags_extra", []))
        if f["conflict"]: flags.append("mixed_pages")
        if f.get("strict_conflict") and not f["conflict"] and f["link"]: flags.append("relaxed_conflict_ignored")
        if fb["mixed"]: flags.append("mixed_folder")
        if not f["ev"]["uhids"] and not f["ev"]["uhid_raw"]: flags.append("no_readable_uhid")
        if f["ev"]["baby"]: flags.append("baby_record")
        if f["ev"]["external_ids"]: flags.append("external_id")
        if f["ev"]["outside"]: flags.append("outside_document")
        if f["link"]:
            rung, cand = f["link"]
            f["verdicts"].setdefault(rung if rung != "R4+R5" else "R5", {"linked": True})
            flags += self._flags_for(f, cand)
            if cand.get("newborn_pages"): flags.append("newborn_in_mother_chart")
            tot = sum(fb["patients"].values())
            if tot:
                dom, n = fb["patients"].most_common(1)[0]
                if (cand["individual_id"] != dom and n >= self.cfg["misfile_min_dominant"] and n / tot >= self.cfg["misfile_dominant_share"]):
                    flags.append("misfiled_in_folder")
            r1 = f["verdicts"].get("R1", {})
            score = cand["score"]
            second = [c["score"] for c in f["cands"] if c["individual_id"] != cand["individual_id"] and not c["blocks"]]
            margin = round(score - (max(second) if second else 0.0), 3)
            return _record(f["file"], f["ev"], self.reg, self.cfg, rung, cand, f["verdicts"], flags, [], margin, score, "linked", f["cands"])
        reasons = []
        for k in ("R1", "R2", "R3", "R4", "R5", "FAMILY"):
            v = f["verdicts"].get(k)
            if v and not v.get("linked") and v.get("reason") and not str(v["reason"]).startswith("skipped"): reasons.append(f"{k}:{v['reason']}")
        if not f["ev"]["uhids"] and f["ev"]["uhid_raw"]: reasons.append("uhid_unparseable")
        if f["ev"]["uhids"] and not any(u in self.reg.known_uhids for u in f["ev"]["uhids"]) and not f["cands"]: reasons.append("uhid_not_in_registry")
        if f["verdicts"].get("R4", {}).get("verdict") == "same":
            reasons.append("needs_cross_confirm")
        r2 = f["r2"]
        return _record(f["file"], f["ev"], self.reg, self.cfg, "R6", None, f["verdicts"], flags, reasons or ["no_evidence"], r2["margin"], r2["score"], "unresolved", f["cands"])

    def scorecard(self, fs, recs, folder):
        card = defaultdict(lambda: {"files": 0, "linked": 0, "unresolved": 0, "mixed_folders": 0, "no_readable_uhid": 0,
                                    "misfiled_pages": 0, "misread_uhids_corrected": 0})
        for f, r in zip(fs, recs):
            c = card[f["batch"] or "(no batch)"]
            c["files"] += 1; c[r["status"]] += 1
            c["no_readable_uhid"] += "no_readable_uhid" in r["flags"]
            c["misfiled_pages"] += "misfiled_in_folder" in r["flags"]
            c["misread_uhids_corrected"] += "uhid_corrected" in r["flags"]
        for b, fb in folder.items():
            if fb["mixed"]: card[b or "(no batch)"]["mixed_folders"] = 1
        return dict(card)
