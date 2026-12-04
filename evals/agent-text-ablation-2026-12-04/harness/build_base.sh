#!/usr/bin/env bash
# Build a pristine, history-free source tree for one task base commit.
set -euo pipefail
task=$1 sha=$2
W=~/work/nrw-events-agent-text-ablation
A=$TMPDIR/ablate-nrw
out=$A/base-$task
rm -rf "$out"; mkdir -p "$out"
git -C "$W" archive "$sha" | tar -x -C "$out"
echo "$out"
