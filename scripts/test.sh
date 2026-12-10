#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Import only the optional data path. Tests use temporary loopback endpoints.
if [[ -f .env ]]; then
  ALFWORLD_DATA="$(source .env; printf '%s' "${ALFWORLD_DATA:-}")"
  if [[ -n "$ALFWORLD_DATA" ]]; then export ALFWORLD_DATA; else unset ALFWORLD_DATA; fi
fi
export PYTHONDONTWRITEBYTECODE=1 PYTHONHASHSEED=0 SF_ROOT="$PWD" SF_SEED=300 SF_SUITE=full POLARS_MAX_THREADS=2
export SOPBENCH_ROOT="$PWD/benchmark/sopbench" SCHEMAFLEX_TS_SPEC_DIR="$PWD/code/schemas/toolsandbox_compiled"
python3 tests/test_driver.py
PYTHONPATH="$PWD/code:$PWD/benchmark/sopbench:$PWD/code/adapters/sopbench" .venvs/sopbench/bin/python tests/sop_control.py
PYTHONPATH="$PWD/code:$PWD/benchmark/toolsandbox:$PWD/code/adapters/toolsandbox" .venvs/toolsandbox/bin/python tests/ts_catalog.py
python3 tests/loopback.py "$@"
