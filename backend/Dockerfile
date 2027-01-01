FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    R2A_MODEL_DIR=/app/models \
    R2A_DATA_DIR=/app/data

# ffmpeg does all frame I/O and audio muxing.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY scripts ./scripts

# Official AnimeGANv3 v1.1.0 ONNX weights (~4 MB each) are downloaded at build
# time, never baked into git. Rebuild with --no-cache to refresh them.
RUN python scripts/download_models.py --model-dir /app/models

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
