FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LABELER_HOST=0.0.0.0 \
    LABELER_PORT=8765 \
    LABELER_DATA_DIR=/data

WORKDIR /app

COPY pyproject.toml README.md ./
COPY app ./app
COPY scripts ./scripts

RUN pip install --no-cache-dir . && \
    mkdir -p /data && \
    useradd -r -u 10001 labeler && \
    chown -R labeler:labeler /app /data

USER labeler

EXPOSE 8765
VOLUME ["/data"]

CMD ["python", "-m", "app.main"]
