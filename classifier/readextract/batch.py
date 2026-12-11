"""Bedrock batch inference for the backlog (50% price). Four resumable steps, state in <work>/batch.json:
  prepare : route every page; typed pages the cheap reader accepts are finished in real time (written to --out); everything else becomes one JSONL
            model-invocation record per page (shards per model, <= MAX_RECORDS / MAX_BYTES each).
  submit  : upload the shards to S3 and CreateModelInvocationJob (needs an S3 bucket + a service role: see REPORT.md for the exact IAM).
  poll    : GetModelInvocationJob for each shard (one short call; never blocks).
  ingest  : download the output files, parse the combined answer, write the same read/extract records as real-time (cost at 50%).
          A record that errored, was cut off or came back malformed is redone in real time on the same reader, so nothing is dropped.
Record format = Anthropic InvokeModel body: byte-identical constant system prompt per class with cache_control on the LAST system block, no temperature.
Whether batch honours that cache point is NOT verified (needs a live job); ingest tallies cache_read tokens so the first job answers it."""
import io, json, os, re
from . import combined, router, schemas, read as rd, extract as ex
from .cost import PRICES, call_cost, worst_case, BudgetExceeded
from .engines import BEDROCK_IDS, CallFailed
from .pipeline import doc_class, read_jsonl
from .pipeline21 import PageResult, read_record, extract_record

BATCH_DISCOUNT = 0.5
MAX_RECORDS, MAX_BYTES, MIN_RECORDS = 5000, 200 * 1024 * 1024, 100   # Bedrock job limits as documented (records per job >= 100); override after checking quotas
DONE, FAILED = {"Completed", "PartiallyCompleted"}, {"Failed", "Stopped", "Expired"}


def build_max(e, part):
    return 8000 if part == "r" or (part == "c" and not e["with_fields"]) else (ex.EXTRACT_MAX_TOKENS if part == "x" else combined.COMBINED_MAX_TOKENS)


def system_for(cls, with_fields):
    return combined.system_prompt(cls) if with_fields else rd.TRANSCRIBE_PROMPT


def build_record(rid, system, jpeg, max_tokens=combined.COMBINED_MAX_TOKENS, user_text=combined.USER_TEXT):
    import base64
    return {"recordId": rid, "modelInput": {
        "anthropic_version": "bedrock-2023-05-31", "max_tokens": max_tokens,
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],      # constant text, cache point last (only block)
        "messages": [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}},
            {"type": "text", "text": user_text}]}]}}                                        # no temperature (Anthropic)


def parse_output(line):
    """One output JSONL line -> (rid, text, in_tok, out_tok, cache_read, truncated, cache_write) or (rid, None, ...) when the record errored."""
    j = json.loads(line)
    mo = j.get("modelOutput")
    if not mo or j.get("error"):
        return j.get("recordId"), None, 0, 0, 0, False, 0
    u = mo.get("usage", {})
    text = "".join(c.get("text", "") for c in mo.get("content", []) if c.get("type") == "text")
    return (j["recordId"], text, u.get("input_tokens", 0), u.get("output_tokens", 0),
            u.get("cache_read_input_tokens", 0), mo.get("stop_reason") == "max_tokens", u.get("cache_creation_input_tokens", 0))


def batch_cost(engine, in_tok, out_tok, cache_read=0, cache_write=0):
    """Cache reads are 0.1x and cache writes 1.25x the input price."""
    pi, po = PRICES[engine]
    return BATCH_DISCOUNT * ((in_tok * pi + cache_read * pi * 0.1 + cache_write * pi * 1.25 + out_tok * po) / 1e6)


class BatchNotPermitted(RuntimeError):
    pass


IAM_HELP = ("Bedrock batch inference is not permitted for this caller. Missing: iam:PassRole on the batch service role, "
            "bedrock:CreateModelInvocationJob / GetModelInvocationJob / ListModelInvocationJobs / StopModelInvocationJob, and s3:PutObject/GetObject/ListBucket on the batch bucket; "
            "the service role also needs a bedrock.amazonaws.com trust policy and S3 access. Exact policies: docs/BEDROCK-BATCH-IAM.md")


class Batch:
    def __init__(self, work, loader, s3=None, bedrock=None, meter=None):
        self.work, self.loader, self.s3, self.bedrock, self.meter = work, loader, s3, bedrock, meter
        os.makedirs(work, exist_ok=True)
        self.path = os.path.join(work, "batch.json")
        self.st = json.load(open(self.path)) if os.path.exists(self.path) else {"docs": {}, "shards": [], "next_rid": 0}

    def save(self):
        tmp = self.path + ".tmp"
        json.dump(self.st, open(tmp, "w"))
        os.replace(tmp, self.path)

    # ---- prepare ----------------------------------------------------------------------------------------------------
    def prepare(self, deferred, max_records=MAX_RECORDS, max_bytes=MAX_BYTES):
        """deferred: Runner21.defer entries. Writes shard JSONL files under work/ and the page/doc manifest."""
        have = {e["id"] for d in self.st["docs"].values() for e in d["pages"]}
        by_engine = {}
        for d in deferred:
            if d["doc_id"] in self.st["docs"]:
                continue
            self.st["docs"][d["doc_id"]] = d
            for e in d["pages"]:
                if e["id"] not in have:
                    for part in (("r", "x") if e.get("split") else ("c",)):
                        by_engine.setdefault("sonnet" if part == "x" else e["engine"], []).append((e, part))
        n0 = len(self.st["shards"])
        for eng, ents in by_engine.items():
            cur, size = None, 0
            for e, part in ents:
                rid = f"R{self.st['next_rid']:010d}"
                self.st["next_rid"] += 1
                jpeg = self.loader(e["path"])
                if part == "c":
                    rec = build_record(rid, system_for(e["doc_cls"], e["with_fields"]), jpeg, combined.COMBINED_MAX_TOKENS if e["with_fields"] else 8000)
                elif part == "r":     # ruled-table page: the v2 two calls, as two records
                    rec = build_record(rid, rd.TRANSCRIBE_PROMPT, jpeg, 8000)
                else:
                    rec = build_record(rid, schemas.system_prompt(e["doc_cls"]), jpeg, ex.EXTRACT_MAX_TOKENS, "Extract the fields from these pages.")
                rec = json.dumps(rec)
                if cur is None or len(cur["rids"]) >= max_records or size + len(rec) > max_bytes:
                    if cur:
                        self.st["shards"].append(cur)
                    k = len(self.st["shards"])
                    cur, size = {"name": f"shard{k:04d}", "engine": eng, "rids": [], "map": {}, "file": os.path.join(self.work, f"shard{k:04d}.jsonl"), "status": "prepared"}, 0
                    open(cur["file"], "w").close()
                with open(cur["file"], "a") as f:
                    f.write(rec + "\n")
                size += len(rec) + 1
                cur["rids"].append(rid)
                cur["map"][rid] = f"{e['id']}|{part}"
                cur["worst_usd"] = cur.get("worst_usd", 0.0) + BATCH_DISCOUNT * worst_case(cur["engine"], 1, build_max(e, part))
            if cur:
                self.st["shards"].append(cur)
        self.save()
        small = [s["name"] for s in self.st["shards"][n0:] if len(s["rids"]) < MIN_RECORDS]
        return {"shards": len(self.st["shards"]) - n0, "records": sum(len(s["rids"]) for s in self.st["shards"][n0:]), "docs": len(deferred),
                "shards_below_min_records": small}

    # ---- submit / poll ----------------------------------------------------------------------------------------------
    def submit(self, bucket, role_arn, prefix="readextract-v21", tag="re21"):
        for s in self.st["shards"]:
            if s["status"] != "prepared":
                continue
            if len(s["rids"]) < MIN_RECORDS:
                s["status"] = "too_small_run_realtime"      # ingest redoes these pages in real time (never dropped)
                self.save()
                continue
            if self.meter is not None and self.meter.max_usd is not None:
                inflight = sum(x.get("worst_usd", 0.0) for x in self.st["shards"] if x["status"] not in ("prepared", "too_small_run_realtime") and not x.get("ingested") and x["status"] not in FAILED)
                if self.meter.spent + self.meter.reserved + inflight + s.get("worst_usd", 0.0) > self.meter.max_usd:
                    self.save()
                    raise BudgetExceeded(f"batch shard {s['name']}: worst case {s.get('worst_usd', 0.0):.2f} usd + in-flight {inflight:.2f} + spent {self.meter.spent:.2f} exceeds cap {self.meter.max_usd}")
            key = f"{prefix}/{s['name']}.jsonl"
            try:
                self.s3.upload_file(s["file"], bucket, key)
                r = self._create(s, bucket, key, role_arn, prefix, tag)
            except Exception as ex_:
                if "AccessDenied" in str(ex_) or "not authorized" in str(ex_):
                    raise BatchNotPermitted(f"{IAM_HELP}\nAWS said: {str(ex_)[:200]}") from None
                raise
            s.update(status="submitted", job_arn=r["jobArn"], bucket=bucket, out_prefix=f"{prefix}/out/{s['name']}/")
            self.save()
        return [(s["name"], s["status"]) for s in self.st["shards"]]

    def _create(self, s, bucket, key, role_arn, prefix, tag):
        if True:
            r = self.bedrock.create_model_invocation_job(
                jobName=re.sub(r"[^A-Za-z0-9-]", "-", f"{tag}-{s['name']}")[:63], modelId=BEDROCK_IDS[s["engine"]], roleArn=role_arn,
                inputDataConfig={"s3InputDataConfig": {"s3Uri": f"s3://{bucket}/{key}", "s3InputFormat": "JSONL"}},
                outputDataConfig={"s3OutputDataConfig": {"s3Uri": f"s3://{bucket}/{prefix}/out/{s['name']}/"}})
            return r

    def poll(self):
        for s in self.st["shards"]:
            if s["status"] in ("submitted", "InProgress", "Submitted", "Validating", "Scheduled"):
                s["status"] = self.bedrock.get_model_invocation_job(jobIdentifier=s["job_arn"])["status"]
        self.save()
        return {s["name"]: s["status"] for s in self.st["shards"]}

    # ---- ingest -----------------------------------------------------------------------------------------------------
    def _output_lines(self, s):
        pages = self.s3.get_paginator("list_objects_v2").paginate(Bucket=s["bucket"], Prefix=s["out_prefix"])
        for pg in pages:
            for o in pg.get("Contents", []):
                if o["Key"].endswith(".jsonl.out"):
                    body = self.s3.get_object(Bucket=s["bucket"], Key=o["Key"])["Body"].read().decode("utf-8")
                    yield from (l for l in body.splitlines() if l.strip())

    def ingest(self, runner, out_write, done_reads=None):
        """Parse finished shards and write records through `out_write(rec)`. runner is a Runner21 (used for the real-time redo of unusable pages).
        State is saved after every document, so a budget stop or crash never makes a rerun write a document twice."""
        done_reads = done_reads or {}
        stats = {"ok": 0, "redo_realtime": 0, "cache_read_tokens": 0, "in_tok": 0, "docs_written": 0, "errors": 0, "budget_stopped": False}
        pend = {}
        for s in self.st["shards"]:
            if s.get("ingested"):
                continue
            if s["status"] == "too_small_run_realtime":     # never submitted: every page of it is redone in real time
                for v in s["map"].values():
                    pend[tuple(v.rsplit("|", 1))] = (None, 0, 0, 0, False, s["engine"], 0)
                continue
            if s["status"] not in DONE:
                continue
            seen = set()
            for line in self._output_lines(s):
                rid, text, i, o, cr, trunc, cc = parse_output(line)
                if rid not in s["map"]:
                    continue
                seen.add(rid)
                pend[tuple(s["map"][rid].rsplit("|", 1))] = (text, i, o, cr, trunc, s["engine"], cc)
            for rid, v in s["map"].items():     # PartiallyCompleted: records missing from the output are redone, not lost
                if rid not in seen:
                    pend[tuple(v.rsplit("|", 1))] = (None, 0, 0, 0, False, s["engine"], 0)
            s["seen"] = len(seen)
        for d in self.st["docs"].values():
            if d.get("written"):
                continue
            if not all((e["id"], part) in pend for e in d["pages"] for part in self._parts(e)):
                continue   # a shard of this document is not finished yet
            results, failed, spent0 = [], None, runner.meter.spent
            try:
                for e in d["pages"]:
                    pr = self._page_result(runner, d, e, {part: pend[(e["id"], part)] for part in self._parts(e)}, stats, out_write)
                    if pr is None:
                        failed = e
                        break
                    results.append(pr)
            except BudgetExceeded:
                stats["budget_stopped"] = True
                self._ledger(out_write, runner.meter.spent - spent0)    # real-time spend of the aborted redo; the batch cost lands when the document is written
                break
            if failed is not None:
                stats["errors"] += 1
                bc = sum(batch_cost(g[5], g[1], g[2], g[3], g[6]) for e in d["pages"] for g in (pend[(e["id"], part)] for part in self._parts(e)))
                out_write({"kind": "error", "stage": "batch_redo", "id": d["doc_id"], "error": "real-time redo failed after an unusable batch record",
                           "cost_usd": round(bc + runner.meter.spent - spent0, 6)})
                d["written"] = "error"      # same as v2: an error record is ignored on resume, so a normal `run` redoes this document
                self.save()
                continue
            had = {e["id"] for e in d["pages"] if e["had_read"] or e["id"] in done_reads}
            for r in results:
                if r.id not in had:
                    out_write(read_record(r))
            if d["extracting"] and any(r.norm is not None for r in results):
                out_write(extract_record(d["doc_id"], d["doc_cls"], d["page_ids"], results, had))
            d["written"] = True
            stats["docs_written"] += 1
            self.save()
        page_doc = {e["id"]: d for d in self.st["docs"].values() for e in d["pages"]}
        for s in self.st["shards"]:
            if s["status"] in DONE and all(page_doc[v.rsplit("|", 1)[0]].get("written") for v in s["map"].values()):
                s["ingested"] = True
        self.save()
        return stats

    @staticmethod
    def _ledger(out_write, usd):
        if usd > 1e-9:
            out_write({"kind": "spend_adjust", "cost_usd": round(usd, 6)})

    @staticmethod
    def _parts(e):
        return ("r", "x") if e.get("split") else ("c",)

    def _page_result(self, runner, d, e, got, stats, out_write=None):
        """got: {part: (text, in, out, cache_read, truncated, engine)}. Unusable -> the page is redone in real time (full price); what the batch spent stays on the record."""
        base = dict(id=e["id"], doc_id=d["doc_id"], label=e["label"], page_cls=e["page_cls"], flags=e["flags"])
        eng = e["engine"]
        cost = sum(batch_cost(g[5], g[1], g[2], g[3], g[6]) for g in got.values())
        i, o = sum(g[1] for g in got.values()), sum(g[2] for g in got.values())
        stats["cache_read_tokens"] += sum(g[3] for g in got.values())
        stats["in_tok"] += i
        usable = all(g[0] is not None and not g[4] for g in got.values())
        if usable and "c" in got:
            parsed = combined.parse_combined(got["c"][0]) if e["with_fields"] else (got["c"][0], None) if got["c"][0].strip() else None
            if parsed:
                stats["ok"] += 1
                return PageResult(**base, engine=eng, route_reason=e["route_reason"], text=parsed[0], norm=schemas.normalize(d["doc_cls"], parsed[1]) if e["with_fields"] else None,
                                  cost=cost, in_tok=i, out_tok=o, calls=[{"engine": eng, "cost_usd": round(cost, 6), "in_tok": i, "out_tok": o, "role": "batch" if e["with_fields"] else "batch_read_only"}])
        elif usable:
            obj = ex.parse_obj(got["x"][0])
            if got["r"][0].strip() and obj is not None:
                stats["ok"] += 1
                return PageResult(**base, engine=eng, norm_engine="sonnet", route_reason="split", text=got["r"][0], norm=schemas.normalize(d["doc_cls"], obj), cost=cost, in_tok=i, out_tok=o,
                                  calls=[{"engine": eng, "cost_usd": round(cost, 6), "in_tok": i, "out_tok": o, "role": "batch_split"}])
        stats["redo_realtime"] += 1
        p = {"id": e["id"], "path": e["path"]}
        pre = (e["flags"]["handwritten"], e["flags"]["kannada"], e["flags"]["source"], 0.0)
        try:
            if e.get("split"):
                pr = runner._legacy(base, p, e["engine"], "split", d["doc_cls"], self.loader(e["path"]), 0.0, [], [], reason="split")
            else:
                pr = runner.process_page(p, e["label"], e["page_cls"], d["doc_cls"], d["doc_id"], e["with_fields"], force_main=True, pre=pre)
        except CallFailed:
            return None
        pr.cost += cost
        pr.calls = [{"engine": eng, "cost_usd": round(cost, 6), "role": "batch_unusable"}] + pr.calls
        return pr
