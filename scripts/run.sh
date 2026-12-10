#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -f .env && ${SF_NO_ENV:-0} != 1 ]]; then set -a; source .env; set +a; fi
export PYTHON_DOTENV_DISABLED=1
export SF_ROOT="$PWD" PYTHONDONTWRITEBYTECODE=1 LITELLM_LOCAL_MODEL_COST_MAP=True
export POLARS_MAX_THREADS=${POLARS_MAX_THREADS:-2} PYTHONHASHSEED=0
export TAU2_DATA_DIR="$PWD/benchmark/tau2/data" SOPBENCH_ROOT="$PWD/benchmark/sopbench"
export NO_PROXY="127.0.0.1,localhost,${NO_PROXY:-}" no_proxy="127.0.0.1,localhost,${no_proxy:-}"
args=("$@"); b=""; list_only=0
for ((i=0;i<$#;i++)); do
  case "${args[i]}" in
    --experiment) exec python3 scripts/experiment.py "$@" ;;
    --list) list_only=1 ;;
    --benchmark) b=${args[i+1]:-} ;;
  esac
done
case "$b" in
  tau2|toolsandbox|sopbench|alfworld) ;;
  '') exec python3 scripts/run.py "$@" ;;
  *) echo "Unknown benchmark: $b" >&2; exit 2 ;;
esac
if [[ $list_only == 1 ]]; then exec python3 -B scripts/run.py "$@"; fi
export PYTHONPATH="$PWD/code:$PWD/code/adapters/$b:$PWD/benchmark/$b/src:$PWD/benchmark/$b"
py=".venvs/$b/bin/python"
[[ -x "$py" ]] || { echo "Run bash scripts/setup.sh $b" >&2; exit 2; }
exec "$py" -B scripts/run.py "$@"
