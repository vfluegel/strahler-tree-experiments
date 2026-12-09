#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."

stage=${1:-all}
case "$stage" in
    all|baselines|minute|frontier|exclusion|plan|smoke) ;;
    *) echo "Usage: $0 [all|baselines|minute|frontier|exclusion|plan|smoke]" >&2; exit 2 ;;
esac
export PYTHONPATH="$PWD/.cache/cabp/pylib${PYTHONPATH:+:$PYTHONPATH}"
bench=(nice -n 19 python3 jupyter-examples/family_benchmarks.py run --family nester-mu
       --build-dir .cache/cabp/native-new --oink .cache/cabp/oink-old/oink --memory-gib 2)
orders=(--orders table monotone-tab)
fixed=(--backends AD-sym AD-sym+iter PM PM+iter --pairs-only)
output=${NESTER_MU_OUTPUT_DIR:-.cache/nester-mu/runs}
jobs=${JOBS:-2}
baseline=600 minute=60 hour=3600
games=()
exclude=(--games Nester-mu-{3..6})
if [[ $stage == smoke ]]; then
    output=${NESTER_MU_OUTPUT_DIR:-.cache/nester-mu/smoke}
    jobs=1
    baseline=2 minute=1 hour=2
    games=(--games Nester-mu-{1..3})
    exclude=("${games[@]}")
fi

if [[ $stage == all || $stage == baselines || $stage == smoke ]]; then
    "${bench[@]}" "${games[@]}" --backends zielonka@oink zielonka --jobs 1 --seconds "$baseline" \
        --output "$output/zielonka-serial-${baseline}s.json"
fi
if [[ $stage == all || $stage == minute || $stage == smoke ]]; then
    "${bench[@]}" "${games[@]}" "${orders[@]}" --jobs "$jobs" --seconds "$minute" \
        --output "$output/results-${minute}s.json"
fi
if [[ $stage == all || $stage == frontier || $stage == smoke ]]; then
    "${bench[@]}" "${games[@]}" "${orders[@]}" --no-fixed --jobs "$jobs" --seconds "$hour" \
        --output "$output/adaptive-${hour}s.json"
fi
if [[ $stage == all || $stage == exclusion || $stage == plan || $stage == smoke ]]; then
    plan=()
    if [[ $stage == plan ]]; then plan=(--plan-only); fi
    "${bench[@]}" "${exclude[@]}" "${fixed[@]}" --pairs 2:tmax 3:tmax "${plan[@]}" \
        --jobs "$jobs" --seconds "$hour" --output "$output/fixed-tmax-${hour}s.json"
fi
