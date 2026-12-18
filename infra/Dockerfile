FROM python:3.11.18-slim-bookworm@sha256:0f6686ddd2ccdb042d2b5b15f1cc6f015b2fdf5dc159fcccd9d4ad9d70904898 AS runtime
WORKDIR /var/task
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY infra/debian-security-minimums.txt /build/infra/
RUN set -eu; \
    apt-get -o APT::Update::Error-Mode=any update; \
    DEBIAN_FRONTEND=noninteractive apt-get upgrade --yes --with-new-pkgs --no-install-recommends; \
    apt-get check; \
    while read -r package minimum; do \
        installed="$(dpkg-query -W -f='${Version}' "$package")"; \
        if ! dpkg --compare-versions "$installed" ge "$minimum"; then \
            echo "$package $installed is below the required security update $minimum" >&2; \
            exit 1; \
        fi; \
    done < /build/infra/debian-security-minimums.txt; \
    mkdir -p /usr/share/wintergrid/build; \
    sha256sum /var/lib/apt/lists/*_InRelease > /usr/share/wintergrid/build/debian-releases.sha256; \
    dpkg-query -W -f='${binary:Package}\t${Version}\t${Architecture}\n' \
        > /usr/share/wintergrid/build/debian-packages.tsv; \
    rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt backend/requirements-api.txt backend/requirements-inventory.txt backend/requirements-optimization.txt /build/backend/
COPY infra/requirements-bootstrap.txt infra/requirements-lambda.txt /build/infra/
RUN --network=none --mount=type=bind,source=.wheelhouse/linux-amd64,target=/wheelhouse \
    python -m pip install --no-index --find-links=/wheelhouse --no-cache-dir \
    --disable-pip-version-check --only-binary=:all: --require-hashes --force-reinstall \
    --report /usr/share/wintergrid/build/python-bootstrap.json -r /build/infra/requirements-bootstrap.txt \
    && python -m pip install --no-index --find-links=/wheelhouse --no-cache-dir \
    --disable-pip-version-check --only-binary=:all: \
    --report /usr/share/wintergrid/build/python-runtime.json -r /build/infra/requirements-lambda.txt \
    && python -m pip check
COPY backend/wintergrid/ /var/task/wintergrid/
RUN python -m wintergrid.cloud.native

FROM runtime AS integration
COPY backend/requirements-dev.txt /build/backend/
RUN --network=none --mount=type=bind,source=.wheelhouse/linux-amd64,target=/wheelhouse \
    python -m pip install --no-index --find-links=/wheelhouse --no-cache-dir \
    --disable-pip-version-check --only-binary=:all: -r /build/backend/requirements-dev.txt \
    && python -m pip check
COPY backend/tests/ /var/task/backend/tests/
COPY pyproject.toml /var/task/
ENTRYPOINT ["python", "-m", "pytest"]

FROM runtime AS lambda
ENTRYPOINT ["python", "-m", "awslambdaric"]
CMD ["wintergrid.cloud.handlers.api"]
