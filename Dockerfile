FROM golang:1.27.5-trixie@sha256:523e75d7317f946a01ec5c2be132f9b54a7440a23c82cc1c05410652921e8001 AS age
RUN git clone --quiet --depth 1 --branch v1.4.0 https://github.com/FiloSottile/age /src \
 && test "$(git -C /src rev-parse HEAD)" = 27282b6f4feedd127d810e21e119d1ca61fcbadb \
 && cd /src \
 && CGO_ENABLED=0 GOTOOLCHAIN=local GOFLAGS=-mod=readonly go build -o /opt/age/ -trimpath ./cmd/age ./cmd/age-keygen \
 && cat LICENSE .github/workflows/LICENSE.suffix.txt > /opt/age/LICENSE

FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

RUN apt-get update \
 && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 \
      fonts-liberation fonts-dejavu-core fonts-droid-fallback tzdata \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* \
 && printf '<?xml version="1.0"?>\n<fontconfig><dir>/usr/share/fonts-droid-fallback/truetype</dir></fontconfig>\n' \
      > /etc/fonts/conf.d/66-droid-sans-fallback-korean.conf \
 && fc-cache -f

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    CRM_DB=/data/crm.db CRM_STORAGE_CFG=/data/storage.json CRM_PHOTOS_ROOT=/photos CRM_GALLERY_ROOT=/data/galleries \
    CRM_PORT=8780

WORKDIR /app
COPY requirements.lock ./
RUN pip install --require-hashes --no-deps -r requirements.lock \
 && pip uninstall -y pip \
 && rm -rf /usr/local/lib/python3.13/ensurepip /usr/local/lib/python3.13/site-packages/setuptools* /usr/local/bin/pip*

COPY --from=age /opt/age/age /opt/age/age-keygen /usr/local/bin/
COPY --from=age /opt/age/LICENSE /usr/local/share/doc/age/LICENSE
COPY . .
RUN python -c "import sys, agecrypt as A; sys.exit(0 if A.verified_dir('/usr/local/bin', A.BUILT_PINS) else 'age: not the pinned build')"
RUN python -m compileall -q /usr/local/lib/python3.13 /app \
 && useradd --system --uid 10001 --home-dir /data --shell /usr/sbin/nologin lumenaureum \
 && mkdir -p /data /photos && chown lumenaureum:lumenaureum /data /photos

ARG LUMENAUREUM_BUILD=""
ENV LUMENAUREUM_BUILD=${LUMENAUREUM_BUILD}
ARG LUMENAUREUM_BUILT=""
ENV LUMENAUREUM_BUILT=${LUMENAUREUM_BUILT}
USER lumenaureum
VOLUME ["/data", "/photos"]
EXPOSE 8780
HEALTHCHECK --interval=60s --timeout=5s --start-period=30s \
  CMD ["python", "-I", "-S", "/app/healthcheck.py"]
CMD ["python", "serve.py"]
