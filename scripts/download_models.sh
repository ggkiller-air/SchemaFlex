#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -f .env ]]; then set -a; source .env; set +a; fi
export NO_PROXY="localhost,127.0.0.1,${NO_PROXY:-}"
exec .venvs/inference/bin/python scripts/models.py download "$@"
