"""Shared contract for classifier.run. Every stage module takes a Ctx and reads/writes only the paths below (all under ctx.out)."""
import json, os
from dataclasses import dataclass, field

HOSPITALS = {   # KX hospital_uid per code; path_hints = lower-case substrings of a Drive/GCS path that identify the hospital's own folder
    "EHRC": {"uid": "vZmEPseTKP3vS3DrZzrv", "name": "Even Hospital, Race Course Road", "path_hints": ["race course road", "rcr"]},
    "EHBR": {"uid": "F8jrPHlVTWsvNtB1Iz0k", "name": "Even Hospital, Bannerghatta Road", "path_hints": ["bannerghatta", "ehbr"]},
    "EHIN": {"uid": "qVRaCiMTi0yfVVbFvxnd", "name": "Even Hospital, Indiranagar", "path_hints": ["indiranagar", "indira nagar", "ehin"]},
}
STAGES = ["ingest", "route", "classify", "novelty", "read", "identity", "resolve", "sheet", "report", "file"]
DEFAULT_STAGES = [s for s in STAGES if s != "file"]     # `file` stages a filing package (writes to GCS unless --filing-dir): runs only when named
READERS = ["max-lanes", "modal-ft", "bedrock"]     # default order; bedrock always last, and only when named in --readers


@dataclass
class Ctx:
    out: str
    hospital: str
    source: str = None
    max_usd: float = 0.0
    readers: list = field(default_factory=list)        # subset of READERS, in the order given (bedrock forced last)
    stages: list = field(default_factory=lambda: list(DEFAULT_STAGES))
    student: bool = False                               # use the CPU student first pass (default off)
    student_run: str = None                             # dir with model.onnx + classes.json
    student_thresholds: str = None                      # json {"default": 0.991, "family": {FAMILY: t}}
    max_lanes_glob: str = None                          # glob of out_*.jsonl produced by Max lanes
    modal_ft_glob: str = None
    identity_cache: str = None                          # jsonl of earlier identity reads (rows as classifier.identity.extract writes), reused before any model call
    registry: str = None                                # KX registry csv (uhid,patient_name,gender,age,hospital_uid) -> filtered by hospital uid
    visits: str = None                                  # admissions csv (src,uhid,ip,adm,dis,hospital_uid)
    resolver_path: str = None                           # dir to put on PYTHONPATH so `python -m classifier.resolver` is found (until merged)
    resolver_offline: bool = True                       # no resolver model calls unless --resolver-online
    objects_dir: str = None                             # local dir of already-downloaded objects <sha256> (else GCS)
    seed_dir: str = None                                # pipeline batch dir whose titles/panel outputs may be reused
    resolver_profile: str = "batch"                     # resolver profile name (classifier.resolver.config.PROFILES); same default as run-batch
    decisions: str = None                               # human review decisions: dir or gs://clinical-infra-mrd-drive-mirror/review/decisions/ (snapshotted into <out>/resolve/decisions/ for the run)
    log: object = print

    @property
    def uid(self): return HOSPITALS[self.hospital]["uid"]
    def p(self, *a): return os.path.join(self.out, *a)
    # --- paths
    @property
    def ingest_manifest(self): return self.p("ingest", "manifest.jsonl")   # rows: sha256, rel, kind, object, status, hospital, vendor, size
    @property
    def files_jsonl(self): return self.p("ingest", "files.jsonl")          # resolver files: {file, sha256, batch, rel, source}
    @property
    def work(self): return self.p("work")                                  # classifier.pipeline batch dir (routed/, final_labels.jsonl, titles.jsonl ...)
    @property
    def pages_jsonl(self): return self.p("classify", "pages.jsonl")        # one row per page: id, sha256, page(0-based), path, form_code, form_name, family, pulse_class, decided_by, blank, vendor
    @property
    def novelty_report(self): return self.p("novelty", "novelty_report.json")
    @property
    def read_out(self): return self.p("read", "reads.jsonl")               # readextract schema: kind=read per page, kind=extract per doc
    @property
    def read_pending(self): return self.p("read", "pending.jsonl")         # page ids no reader has covered yet: {id, reason}
    @property
    def read_summary(self): return self.p("read", "summary.json")
    @property
    def identity_jsonl(self): return self.p("identity", "identity.jsonl")  # classifier.identity.extract schema
    @property
    def resolve_dir(self): return self.p("resolve")                        # results.jsonl (+ .scorecard.json)
    @property
    def sheet_xlsx(self): return self.p("sheet", "patients.xlsx")          # Pages / Patients / Unlinked / Method
    @property
    def report_json(self): return self.p("report", "batch_report.json")
    @property
    def report_md(self): return self.p("report", "batch_report.md")
    @property
    def state(self): return self.p("run_state.json")                       # {stage: {"done": bool, "at": ts, "info": {...}}}


def read_jsonl(path):
    out = []
    if os.path.exists(path):
        for l in open(path, encoding="utf-8"):
            try: out.append(json.loads(l))
            except ValueError: pass
    return out


def write_jsonl_atomic(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, path)
