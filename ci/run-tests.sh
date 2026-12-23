#!/usr/bin/env bash
# Run the test suite in a clean Python container (the Jenkins server only has Docker).
set -euo pipefail
cd "$(dirname "$0")/.."

# The container runs as root; the last step hands the files back so the
# workspace can be cleaned afterwards. $0 inside bash -c is "uid:gid".
docker run --rm \
    -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$PWD":/src -w /src \
    python:3.12-slim \
    bash -c 'pip install -q -r requirements/dev.txt && python -m pytest -q -p no:cacheprovider; rc=$?; chown -R "$0" /src; exit $rc' \
    "$(id -u):$(id -g)"
