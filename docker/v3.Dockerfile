FROM python:3.12.14-slim-bookworm@sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e

COPY v3-tests.lock /tmp/v3-tests.lock
RUN python -m pip install --no-cache-dir --require-hashes --only-binary=:all: -r /tmp/v3-tests.lock \
 && python -m pip check \
 && useradd --uid 1000 --create-home sandbox

USER 1000:1000
WORKDIR /workspace
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
