# Official Python 3.12.16 slim-bookworm OCI index (amd64 and arm64).
FROM docker.io/library/python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.lock ./
RUN python -m pip --disable-pip-version-check install --no-cache-dir --only-binary=:all: --require-hashes -r requirements.lock \
    && rm requirements.lock \
    && groupadd --gid 10001 lan \
    && useradd --uid 10001 --gid 10001 --no-create-home --no-log-init lan \
    && install -d -o lan -g lan -m 0750 /data
COPY lan/ ./lan/
COPY web/ ./web/
COPY scripts/ ./scripts/

USER 10001:10001
EXPOSE 8080
VOLUME ["/data"]
HEALTHCHECK --interval=5s --timeout=3s --start-period=25s --retries=6 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8080/healthz', timeout=2).close()"]
CMD ["python", "-m", "uvicorn", "lan.asgi:app", "--host", "0.0.0.0", "--port", "8080", "--no-proxy-headers"]
