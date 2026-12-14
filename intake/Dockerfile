FROM python:3.12-slim
WORKDIR /app
COPY intake/requirements.txt intake/requirements.txt
RUN pip install --no-cache-dir -r intake/requirements.txt
COPY mrdcommon mrdcommon
COPY upload upload
COPY intake intake
ENTRYPOINT ["python", "-m", "intake.main"]
