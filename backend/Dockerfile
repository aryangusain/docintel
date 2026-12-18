FROM python:3.13.15-slim-trixie

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    FASTEMBED_CACHE_PATH=/models

# uid 1000 is also the default user on Ubuntu EC2, so a mounted eval/.cache stays writable.
# /models gets its owner here; a new named volume mounted there inherits it.
RUN useradd --uid 1000 --create-home app \
    && mkdir /models \
    && chown app:app /models

# The repo layout is kept (/app/backend, eval/ mounted at /app/eval): scripts resolve paths from it.
WORKDIR /app/backend

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app app
COPY scripts scripts

USER app
EXPOSE 8000

# One worker: indexing recovery and the reranker lock assume a single process.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
