#!/usr/bin/env bash
# Benchmark: install a heavy package set three times and compare:
#   1) direct PyPI (baseline)
#   2) through proxymypip with empty cache  (cold)
#   3) through proxymypip with populated cache (warm)
#
# Usage:
#   ./bench.sh                                    # default packages
#   PACKAGES="numpy pandas" ./bench.sh            # custom set
#
# Requires: docker, docker compose, awk. Run from repo root.

set -euo pipefail

# Stop Git-Bash / MSYS from rewriting absolute paths inside docker exec
# arguments (e.g. /cache -> C:/Program Files/Git/cache).
export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL='*'

PACKAGES=${PACKAGES:-"numpy pandas scipy scikit-learn requests fastapi sqlalchemy pydantic httpx uvicorn"}
PYTHON_IMAGE=${PYTHON_IMAGE:-python:3.12-slim}
NETWORK=${NETWORK:-pypi-cache}
PROXY_HOST=pypi-cache
PROXY_PORT=8080

LAST_ELAPSED=""
time_run() {
    local label=$1; shift
    local start end
    start=$(date +%s.%N)
    if "$@" >/dev/null 2>&1; then
        end=$(date +%s.%N)
        LAST_ELAPSED=$(awk "BEGIN{printf \"%.2f\", $end - $start}")
        printf "  %-25s %ss\n" "$label" "$LAST_ELAPSED"
    else
        end=$(date +%s.%N)
        LAST_ELAPSED=$(awk "BEGIN{printf \"%.2f\", $end - $start}")
        printf "  %-25s FAILED after %ss\n" "$label" "$LAST_ELAPSED"
        return 1
    fi
}

# Use `pip download` (not install) so we measure the network path, not wheel
# extraction / native build steps that don't depend on the proxy.
pip_direct() {
    docker run --rm "$PYTHON_IMAGE" \
        pip download --no-cache-dir --quiet --disable-pip-version-check \
            --dest /tmp/dl $PACKAGES
}

pip_via_proxy() {
    docker run --rm --network "$NETWORK" \
        -e PIP_INDEX_URL="http://$PROXY_HOST:$PROXY_PORT/simple/" \
        -e PIP_TRUSTED_HOST="$PROXY_HOST" \
        "$PYTHON_IMAGE" \
        pip download --no-cache-dir --quiet --disable-pip-version-check \
            --dest /tmp/dl $PACKAGES
}

clear_proxy_cache() {
    docker compose exec -T pypi-cache sh -c \
        'rm -rf /cache/files/* /cache/index/* 2>/dev/null; mkdir -p /cache/files /cache/index'
}

wait_for_proxy() {
    for _ in $(seq 1 30); do
        if docker compose exec -T pypi-cache \
            python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/simple/', timeout=2).read()" \
            >/dev/null 2>&1; then
            return 0
        fi
        sleep 0.5
    done
    echo "proxy did not become ready" >&2
    return 1
}

echo "Bringing up proxy..."
docker compose up -d --build >/dev/null
wait_for_proxy

echo "Pre-pulling $PYTHON_IMAGE..."
docker pull -q "$PYTHON_IMAGE" >/dev/null

echo
echo "Packages: $PACKAGES"
echo "============================================"

echo "[1/3] direct PyPI"
time_run "install" pip_direct; T1=$LAST_ELAPSED

echo "[2/3] proxy cold (empty cache)"
clear_proxy_cache
time_run "install" pip_via_proxy; T2=$LAST_ELAPSED

echo "[3/3] proxy warm (populated cache)"
time_run "install" pip_via_proxy; T3=$LAST_ELAPSED

echo "============================================"
SPEEDUP=$(awk "BEGIN{printf \"%.1f\", $T1 / $T3}")
SAVED=$(awk "BEGIN{printf \"%.1f\", $T1 - $T3}")
echo "Warm cache is ${SPEEDUP}x faster than direct (${SAVED}s saved per install)."
echo
echo "Cache footprint:"
docker compose exec -T pypi-cache du -sh /cache/files /cache/index 2>/dev/null || true
