FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY requirements.lock .
RUN pip install --require-hashes --no-cache-dir -r requirements.lock \
 && useradd --create-home --uid 10001 rag \
 && mkdir -p /app/storage && chown rag:rag /app/storage

COPY --chown=rag:rag . .
USER rag

EXPOSE 8000 7860
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/health').status!=200)"
# Ingestion is a separate step (docker run ... python -m rag.ingest) so a provider outage
# can't stop the API from starting; the API serves the existing index meanwhile.
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
