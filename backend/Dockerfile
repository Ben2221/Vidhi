FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr \
      tesseract-ocr-hin tesseract-ocr-mar tesseract-ocr-ben tesseract-ocr-guj tesseract-ocr-pan \
      tesseract-ocr-tam tesseract-ocr-tel tesseract-ocr-kan tesseract-ocr-mal tesseract-ocr-ori \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 vidhi
WORKDIR /app
COPY pyproject.toml requirements.lock ./
RUN pip install --require-hashes -r requirements.lock
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./
COPY scripts ./scripts
COPY evals ./evals
RUN pip install --no-deps . && mkdir -p /app/data && chown vidhi /app/data
USER vidhi
EXPOSE 8000
# The app writes its own access log with route templates; uvicorn's would log raw paths, which can hold
# calendar-feed secrets. Set FORWARDED_ALLOW_IPS to the load balancer's address so client IPs are trusted.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-access-log"]
