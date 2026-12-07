#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/.aux
opt=()
if [[ ${1:-} == --fresh ]]; then opt+=(-g); shift; fi
if (( $# > 0 )); then echo 'usage: ./build.sh [--fresh]' >&2; exit 2; fi
# latexmk 4.76 emits its dependency recorder beside the PDF when emulating an aux directory.
if [[ -f build/.aux/main.fls && ! -f build/main.fls ]]; then
  mv build/.aux/main.fls build/main.fls
fi
stash_recorder() { if [[ -f build/main.fls ]]; then mv -f build/main.fls build/.aux/main.fls; fi; }
trap stash_recorder EXIT
dirs=(-emulate-aux-dir -auxdir=build/.aux -outdir=build)
# -gg deletes the open PDF and breaks LaTeX Workshop's file watcher.
# Clean only intermediates, then force a rebuild while the PDF stays available.
if (( ${#opt[@]} )); then latexmk -c -pdf "${dirs[@]}" main.tex; fi
latexmk "${opt[@]}" -pdf -halt-on-error -file-line-error -interaction=nonstopmode "${dirs[@]}" main.tex
if grep -Eq 'There were undefined references|There were undefined citations|multiply defined' build/.aux/main.log; then
  echo 'Inspect build/.aux/main.log for unresolved references.' >&2
  exit 1
fi
if grep -Eq 'Overfull \\[hv]box' build/.aux/main.log; then
  echo 'Layout warning: inspect build/.aux/main.log for overflowing content.' >&2
fi
