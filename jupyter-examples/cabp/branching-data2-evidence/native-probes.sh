#!/usr/bin/env bash
set -eu
# Run from the repository root.
scratch=${CABP_CONTROL_DIR:-.cache/cabp/branching-data2-controls}
mkdir -p "$scratch"
solver=.cache/cabp/native-new/pg2pmdot
fixture=jupyter-examples/cabp/cabp-data2-branching-bisim.pg
export STRAHLER_PM_BACKEND=simd
for case in "$@"; do
    backend=${case%-*}
    t=${case#*-}
    args=()
    case $backend in
        pm) ;;
        iter) args=(--iter-shave --repeat-fixed) ;;
        *) exit 2 ;;
    esac
    [[ $t =~ ^[0-9]+$ ]]
    printf 'start %s %s\n' "$case" "$(date -Is)"
    code=0
    systemd-run --user --scope -q -p MemoryMax=2G nice -n 19 timeout --signal=KILL 600s "/usr/bin/time" -f 'elapsed=%e maxrss_kib=%M exit=%x' "$solver" --algorithm=strahler --k=2 "--t=$t" --stats --format=json "${args[@]}" "$fixture" > "$scratch/$case.json" 2> "$scratch/$case.log" || code=$?
    printf '%s exit=%s %s\n' "$case" "$code" "$(date -Is)"
    cat "$scratch/$case.log"
done
