FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Install system dependencies: Tesseract (UZ/EN/RU), LibreOffice headless, libmagic, Unicode fonts
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    tesseract-ocr-rus \
    tesseract-ocr-uzb \
    tesseract-ocr-uzb-cyrl \
    libreoffice-writer \
    libreoffice-calc \
    libreoffice-common \
    libmagic1 \
    fonts-dejavu-core \
    fonts-liberation \
    poppler-utils \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .
RUN chmod +x /app/docker/entrypoint.sh \
    && mkdir -p /app/storage/uploads /app/storage/outputs /app/storage/tmp \
    && useradd --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["python", "-m", "app.run_all"]
