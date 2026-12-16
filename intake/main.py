"""Cloud Run job entrypoint: python -m intake.main <batch_id> [--local-fake]"""
import argparse, logging, os, sys
from mrdcommon.store import GcsStore
from .pipeline import run_batch
from .models import GeminiReader
from .vendor.classifier_v3 import catalogue_prompt


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("batch_id")
    ap.add_argument("--sha256", help="reprocess one file of the batch only")
    ap.add_argument("--once", action="store_true", help="with --sha256: skip the file if already processed or claimed (late-upload trigger)")
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    store = GcsStore(os.environ.get("INBOX_BUCKET", "clinical-infra-mrd-inbox"))
    s = run_batch(store, a.batch_id, GeminiReader(catalogue_prompt()[0]), a.workers, a.sha256, once=a.once)
    return 0 if s["files_needs_attention"] == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
