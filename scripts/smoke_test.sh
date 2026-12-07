#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# == 0 || ${1:-} == --all ]];then set -- tau2 sopbench toolsandbox alfworld;fi
for b in "$@"; do
  bash scripts/run.sh --benchmark "$b" --check
done
