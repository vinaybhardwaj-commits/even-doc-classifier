#!/usr/bin/env bash
# Create the two Modal token secrets in Secret Manager (clinical-infra) from ~/.modal.toml of the machine this runs on, and let the pipeline job read them.
# The values are piped straight from the file into gcloud: never echoed, never put in argv, never written elsewhere. Needs gcloud signed in with secretmanager.admin (V's account).
#   deploy/modal_secret.sh            # create (or add a new version to) mrd-modal-token-id / mrd-modal-token-secret + grant secretAccessor
set -euo pipefail
PROJECT=${PROJECT:-clinical-infra}; SA=${SA:-mrd-pipeline@clinical-infra.iam.gserviceaccount.com}; TOML=${MODAL_TOML:-$HOME/.modal.toml}; PROFILE=${MODAL_PROFILE:-}
[ -r "$TOML" ] || { echo "no readable $TOML (run: modal token set ...)" >&2; exit 1; }
# print one value of the active (or named) profile; python only reads the file and writes the value to stdout (a pipe), nothing else
val() { python3 -c '
import sys, os
try: import tomllib as T
except ImportError:
    import tomli as T
d = T.load(open(sys.argv[1], "rb")); p = sys.argv[3] or next((k for k, v in d.items() if isinstance(v, dict) and v.get("active")), None) or (list(d)[0] if len(d) == 1 else None)
if not p or p not in d or not d[p].get(sys.argv[2]): sys.exit("modal profile / key not found in " + sys.argv[1])
sys.stdout.write(d[p][sys.argv[2]])' "$TOML" "$1" "$PROFILE"; }
put() {   # $1 secret name, $2 toml key
  if ! gcloud secrets describe "$1" --project "$PROJECT" >/dev/null 2>&1; then gcloud secrets create "$1" --project "$PROJECT" --replication-policy=automatic --data-file=<(val "$2") >/dev/null
  else val "$2" | gcloud secrets versions add "$1" --project "$PROJECT" --data-file=- >/dev/null; fi
  gcloud secrets add-iam-policy-binding "$1" --project "$PROJECT" --member "serviceAccount:$SA" --role roles/secretmanager.secretAccessor >/dev/null
  echo "ok: $1 (value not shown); secretAccessor -> $SA"
}
put mrd-modal-token-id token_id
put mrd-modal-token-secret token_secret
echo "done. Redeploy the job: deploy/deploy_pipeline.sh"
