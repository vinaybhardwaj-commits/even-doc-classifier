# mrd-pipeline: one image, one entry point (python -m classifier.run.batch --batch <id>). Build context = repo root.
# No credentials are baked in: GCP uses the job's service account (ADC); Bedrock keys arrive as Secret Manager env vars (see deploy/mrd-pipeline.job.yaml).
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
