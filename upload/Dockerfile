FROM python:3.12-slim
WORKDIR /app
COPY upload/requirements.txt upload/requirements.txt
RUN pip install --no-cache-dir -r upload/requirements.txt
COPY common common
COPY upload upload
ENV PORT=8080
CMD ["sh", "-c", "uvicorn upload.app:app_factory --factory --host 0.0.0.0 --port ${PORT}"]
