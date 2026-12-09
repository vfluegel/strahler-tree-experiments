#!/usr/bin/env bash
set -eu
export PYTHONPATH="$PWD/.cache/cabp/pylib${PYTHONPATH:+:$PYTHONPATH}"
exec python3 jupyter-examples/cabp_sweep.py "$@"
