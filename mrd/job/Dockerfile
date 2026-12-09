FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir google-cloud-storage==3.18.0 pypdf==7.3.1 google-genai==3.8.0
COPY mrd/v2_common.py mrd/classify_pages.py mrd/job/job_main.py /app/
COPY taxonomy/doc_type_taxonomy.csv taxonomy/form_guide.json taxonomy/title_map.csv taxonomy/title_manual.csv /app/data/
ENV MRD_TAXONOMY=/app/data/doc_type_taxonomy.csv MRD_GUIDE=/app/data/form_guide.json MRD_TITLE_MAP=/app/data/title_map.csv MRD_TITLE_MANUAL=/app/data/title_manual.csv PYTHONUNBUFFERED=1
CMD ["python", "job_main.py"]
