FROM python:3.13-slim

# Pick up Debian security fixes released after the base image was built.
RUN apt-get update \
    && apt-get -y upgrade \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    GM_DB_PATH=/data/gamemanager.db

WORKDIR /app
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY pyproject.toml README.md ./
COPY gamemanager ./gamemanager
# pip and setuptools are only needed to install; they are removed afterwards so
# their vendored copies (urllib3, msgpack and others) don't ship in the image.
RUN pip install --no-deps . \
    && rm -rf build gamemanager.egg-info \
    && pip uninstall -y setuptools wheel pip \
    && useradd --system --uid 10001 --home /app gamemanager \
    && mkdir -p /data && chown gamemanager /data

USER gamemanager
VOLUME ["/data"]
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"
CMD ["python", "-m", "gamemanager"]
