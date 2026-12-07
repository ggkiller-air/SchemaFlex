#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -f .env ]]; then set -a; source .env; set +a; fi
command -v uv >/dev/null || { echo 'Install uv first (see README.md)' >&2; exit 2; }
export UV_SYSTEM_CERTS=true UV_HTTP_TIMEOUT=${UV_HTTP_TIMEOUT:-180} PYTHONDONTWRITEBYTECODE=1
if [[ $# == 0 || ${1:-} == --all ]]; then set -- tau2 sopbench toolsandbox alfworld;fi
for b in "$@"; do
  case "$b" in
    tau2|inference) py=3.12 ;;
    sopbench) py=3.11 ;;
    toolsandbox) py=3.9 ;;
    alfworld) py=3.10 ;;
    alfworld-data)
      PYTHONPATH="$PWD/benchmarks/alfworld" .venvs/alfworld/bin/python benchmarks/alfworld/scripts/alfworld-download
      continue ;;
    lightwm)
      rev=dc1c78d4e579a5e73ac6925d1c67796df876bbd6
      if [[ ! -d .cache/lightwm/.git ]];then
        git clone --no-checkout https://github.com/BloomChant/LightWM-teamwork.git .cache/lightwm
        git -C .cache/lightwm checkout --detach "$rev"
      fi
      [[ $(git -C .cache/lightwm rev-parse HEAD) == "$rev" ]] || exit 1
      continue ;;
    *) echo "Unknown environment $b" >&2;exit 2 ;;
  esac
  if [[ $b != inference ]]; then
    if [[ ! -e "benchmarks/$b/.git" ]];then
      git submodule update --init --depth 1 -- "benchmarks/$b"
    fi
    expected=$(git rev-parse "HEAD:benchmarks/$b" 2>/dev/null || git rev-parse ":benchmarks/$b")
    [[ $(git -C "benchmarks/$b" rev-parse HEAD) == "$expected" ]] || { echo "Check submodule revision for $b" >&2; exit 1; }
  fi
  v="$PWD/.venvs/$b"
  if [[ ! -x $v/bin/python ]];then uv venv --python "$py" "$v";fi
  "$v/bin/python" -c 'import sys;assert "%d.%d"%sys.version_info[:2]==sys.argv[1]' "$py"
  uv pip sync --python "$v/bin/python" "environments/$b/requirements.lock"
  uv pip check --python "$v/bin/python"
done
