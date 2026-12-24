FROM python:3.12-slim AS base

ARG VCS_REF=local
ARG SOURCE_URL=https://github.com/mightymax/authorities-etl
LABEL org.opencontainers.image.source=$SOURCE_URL
LABEL org.opencontainers.image.revision=$VCS_REF

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp
WORKDIR /app
COPY pyproject.toml ./
COPY authorities_etl ./authorities_etl
# Preserve the CLI's source-relative fixture lookup; exclude legacy exports.
COPY static/authority/sourceData/*.json ./static/authority/sourceData/
COPY static/places/ ./static/places/
# Archive-heading links and their PROV-O, added to every whole run.
COPY static/archive-names/ ./static/archive-names/
RUN python -m pip install --no-cache-dir -e . \
    && mkdir -p /work/output \
    && chown -R 10001:0 /work && chmod -R g=u /work

FROM base AS test
RUN python -m pip install --no-cache-dir -e ".[test]"
COPY tests ./tests
USER 10001:0
RUN --network=none python -m pytest -q -p no:cacheprovider

FROM base AS runtime
COPY tests/container_smoke.py /app/container_smoke.py
USER 10001:0
ENTRYPOINT ["python", "-m", "authorities_etl.cli"]
CMD ["--help"]
