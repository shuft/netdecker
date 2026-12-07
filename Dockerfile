# Netdecker: Android: Netrunner deck browser + collection editor + photo OCR pipeline.
# Code only: every piece of data lives under /data (bind mounts, see docker/README.md).
#
# Debian (glibc), not Alpine: pillow-heif's prebuilt wheels need glibc.
FROM python:3.12-slim-bookworm

COPY requirements.txt /app/requirements.txt
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates curl tini \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir -r /app/requirements.txt \
 && groupadd --system --gid 10001 netdecker \
 && useradd --system --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin netdecker

WORKDIR /app
COPY catalogue/ /app/catalogue/
COPY docker/ /app/docker/

RUN chmod +x /app/docker/entrypoint.sh /app/catalogue/*.sh && python -m compileall -q /app/catalogue

# The release this image is (v1.2.3 -> 1.2.3; CI sets it): /api/health and the User-Agent say it.
ARG VERSION=dev
ENV NETDECKER_VERSION=$VERSION

# Where the data lives: the /data mounts (catalogue/paths.py reads these). The entrypoint runs as root, hands
# /data to netdecker, and the server runs as netdecker once port 80 is open (serve.py, RUN_AS). The code is
# compiled above, as netdecker can't write beside it.
ENV BIND=0.0.0.0 PORT=80 PYTHONUNBUFFERED=1 RUN_AS=netdecker \
    NETDECKER_DB=/data/collection/netdecker.db NETDECKER_RUNS=/data/collection/runs \
    NETDECKER_PHOTOS=/data/photos NETDECKER_NRDB=/data/nrdb NETDECKER_IMAGES=/data/card-images
EXPOSE 80
# Asks the address the server listens on (BIND: all of them means 127.0.0.1), by the name localhost, which it always
# answers to; https when TLS_CERT is set (serve.py serves HTTPS then; it's optional).
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s \
  CMD h=${BIND:-127.0.0.1}; case "$h" in 0.0.0.0|::) h=127.0.0.1;; *:*) h="[$h]";; esac; \
      curl -fsSk -H 'Host: localhost' "http$([ -n "${TLS_CERT:-}" ] && echo s)://$h:${PORT:-80}/api/health" >/dev/null || exit 1
ENTRYPOINT ["/usr/bin/tini", "--", "/app/docker/entrypoint.sh"]
