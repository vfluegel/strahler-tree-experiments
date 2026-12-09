#!/usr/bin/env bash
set -eu
# Run from the repository root.
scratch=${CABP_CONTROL_DIR:-.cache/cabp/branching-data2-controls}
mkdir -p "$scratch"
fixture=jupyter-examples/cabp/cabp-data2-branching-bisim.pg
cap=(systemd-run --user --scope -q -p MemoryMax=2G nice -n 19 timeout --signal=KILL 600s)
for case in "$@"; do
    code=0
    printf 'start %s %s\n' "$case" "$(date -Is)"
    case $case in
        k2-obstruction)
            "${cap[@]}" python3 jupyter-examples/cabp/branching-data2-evidence/k2-obstruction.py "$fixture" "$scratch/iter-1.json" > "$scratch/$case.log" 2>&1 || code=$?
            ;;
        oink-k-cap|oink-repeat-fixed)
            "${cap[@]}" /usr/bin/time -f 'elapsed=%e maxrss_kib=%M exit=%x' "$scratch/$case" --strpm --no-single --no-loops --no-wcwc -v -i "$fixture" -o "$scratch/$case.sol" > "$scratch/$case.log" 2>&1 || code=$?
            ;;
        *) exit 2 ;;
    esac
    printf '%s exit=%s %s\n' "$case" "$code" "$(date -Is)"
    cat "$scratch/$case.log"
done
