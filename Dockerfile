# mrd-pipeline: one image, one entry point (python -m classifier.run.batch --batch <id>). Build context = repo root.
# No credentials are baked in: GCP uses the job's service account (ADC); Bedrock is keyless (OIDC federation); the Modal token pair arrives as Secret Manager env vars MODAL_TOKEN_ID / MODAL_TOKEN_SECRET (see deploy/mrd-pipeline.job.yaml).
# Default routing = routing/mrd-live.yaml (MedGemma on Modal); the client (`modal`, pinned in requirements-prod.txt) is what classifier/run/c10.py and mreader.py import.
FROM python:3.10-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 WORK_DIR=/tmp/pipeline
WORKDIR /app
COPY requirements-prod.txt .
RUN pip install -r requirements-prod.txt
COPY classifier/ classifier/
COPY taxonomy/ taxonomy/
COPY routing/ routing/
COPY medgemma/loopguard.py medgemma/loopguard.py
COPY docs/filing/ docs/filing/
ENV PYTHONPATH=/app:/app/classifier
ARG GIT_SHA=unknown
ENV GIT_SHA=${GIT_SHA}
RUN useradd -m runner && mkdir -p /tmp/pipeline && chown runner /tmp/pipeline
USER runner
ENTRYPOINT ["python", "-m", "classifier.run.batch"]
