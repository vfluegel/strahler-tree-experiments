#!/usr/bin/env bash
# Run after the one-time setup in README.md, from the CABP worktree root.
set -euo pipefail
rel=${1:?expected strong-bisim or branching-bisim}
d=${2:?expected data size}
w=${3:-1}
[[ $rel =~ ^(strong|branching)-bisim$ && $d =~ ^[1-9][0-9]*$ && $w =~ ^[1-9][0-9]*$ && $d -ge 2 ]]
for seconds in "${PBES_SECONDS:=600}" "${INSTANTIATE_SECONDS:=600}" "${PG2HOA_SECONDS:=600}" "${KNOR_SECONDS:=600}"; do
  [[ $seconds =~ ^[1-9][0-9]*$ ]] || { echo "Stage deadlines must be positive integer seconds" >&2; exit 2; }
done
anchor=0
if [[ $w == 1 && ( $d == 2 || $d == 4 ) ]]; then
  anchor=1
else
  bash "$0" "$rel" 2 1
  bash "$0" "$rel" 4 1
fi
stage="$PWD/.cache/cabp-generator"
image=toinehartman/mcrl2@sha256:7a8a8e7cb62fef64e52280160557da0471739bc7f16c84190f0dce0ed6dd111e
job=$(mktemp -d "$stage/data$d-window$w-$rel.XXXXXX")
echo "Pilot directory $job"
test "$(git -C "$stage/generator" rev-parse HEAD)" = c3579ea8c2e04f569efeaf96a07108b166fe2ffe
git -C "$stage/generator" diff --quiet HEAD -- cases/equivchecking/specs
printf '%s  %s\n' 5a5ffa4f67f17ba18f77a1ae4d3f554ec1c7f2a1d391c4dfea6471097d46708d "$stage/pg2hoa.py" \
  bddd57aba2cf84f1ce06e4c5c73624605efeee0fac62ce881fae7f870e44c7c6 "$stage/knor" | sha256sum -c -

python3 - "$stage/generator" "$job" "$d" "$w" <<'PY'
from pathlib import Path
import runpy, sys
src, out = map(Path, sys.argv[1:3])
get = runpy.run_path(str(src / 'cases/equivchecking/specs/__init__.py'))['get']
for model in ('CABP', 'SWP'):
    spec = get(model).mcrl2(datasize=int(sys.argv[3]), capacity=1, windowsize=int(sys.argv[4]))
    (out / (model + '.mcrl2')).write_text(spec)
PY

# Each new container has a fresh cgroup-v2 high-water mark, including the tool's children.
docker_stage() (
  local metric=$1 seconds=$2 container="cabp-${job##*/}-$1"
  shift 2
  trap 'docker rm -f "$container" >/dev/null' EXIT
  /usr/bin/time -f 'wall_seconds=%e' -o "$job/$metric.time" \
    timeout -k 2 "$seconds" docker run --name "$container" --platform linux/amd64 \
    --cpus=1 --memory=2g --memory-swap=2g --cgroupns=private \
    --user "$(id -u):$(id -g)" -v "$job:/job:Z" -w /job -e REL="$rel" \
    --entrypoint /bin/sh "$image" -ec '
      metric=$1
      shift
      test -r /sys/fs/cgroup/memory.peak
      status=0
      "$@" || status=$?
      cat /sys/fs/cgroup/memory.peak > "$metric.peak_bytes"
      exit "$status"
    ' sh "$metric" "$@"
)
docker_stage pbes "$PBES_SECONDS" sh -ec '
  for model in CABP SWP; do
    mcrl22lps -fnD "$model.mcrl2" "$model.raw.lps"
    lpssuminst -f "$model.raw.lps" "$model.lps"
  done
  lpsbisim2pbes -b"$REL" CABP.lps SWP.lps full.pbes
  pbesconstelm full.pbes game.pbes'
docker_stage instantiate "$INSTANTIATE_SECONDS" pbes2bes -s0 -rjitty -opgsolver game.pbes game.gm

timing='wall_seconds=%e peak_rss_kib=%M'
PYTHONPATH="$stage" /usr/bin/time -f "$timing" -o "$job/pg2hoa.time" \
  timeout -k 2 "$PG2HOA_SECONDS" prlimit --as=2147483648:2147483648 -- python3 -c \
  'from pg2hoa import ParityGame; import sys; ParityGame(sys.argv[1]).toHoa()' "$job/game.gm" > "$job/game.ehoa"
systemd-run --user --scope --quiet -p MemoryMax=2G -p MemorySwapMax=0 \
  /usr/bin/time -f "$timing" -o "$job/knor.time" \
  timeout -k 2 "$KNOR_SECONDS" "$stage/knor" --print-game "$job/game.ehoa" > "$job/game.pg"
sha256sum "$job/game.gm" "$job/game.ehoa" "$job/game.pg" > "$job/hashes"
timeout -k 2 600 prlimit --as=2147483648:2147483648 -- \
  .cache/cabp/native-new/pg2adot --algorithm=zielonka --stats --format=winners "$job/game.pg" \
  > /dev/null 2> "$job/winner.log"

PYTHONPATH=scripts:jupyter-examples python3 - "$job" "$d" "$w" "$rel" "$anchor" <<'PY'
import json, re, sys
from pathlib import Path
from family_benchmarks import HERE, load_winners, sha256
from gen_notebook_families import pg_metadata
job, d, w, rel, anchor = sys.argv[1:]
job = Path(job)
directory = HERE / 'cabp'
info = json.loads((directory / 'manifest.json').read_text())
game = next((g for g in info['games'] if (g['series'], g['data_size'], g['window_size']) ==
             (rel, int(d), int(w))), None)
if anchor == '1' and game is None:
    sys.exit(f'Missing manifest anchor for {rel}, data={d}, window={w}')
observed = pg_metadata(job / 'game.pg')
winner = re.search(r'^start: vertex=0 winner=(even|odd)$', (job / 'winner.log').read_text(), re.M)
if not winner:
    sys.exit('Missing verified initial-state winner')
actual = {key: observed[key] for key in ('vertices', 'edges', 'raw_priorities', 'pg_sha256')}
actual['initial_winner'] = winner[1]
print('Observed:', actual)
if game:
    doc = json.loads((directory / 'results-60s.json').read_text())
    ref = next(r for r in doc['references'] if r['game'] == game['id'])
    path = directory / ref['bitset_file']
    if sha256(path) != ref['bitset_sha256']:
        sys.exit('Reference checksum mismatch')
    even, odd = load_winners(path, game)
    expected = {key: game[key] for key in actual if key != 'initial_winner'}
    expected['initial_winner'] = 'even' if even[0] & 1 else 'odd'
    if actual != expected:
        sys.exit(f'Anchor mismatch. Expected {expected}. Inspect this run before increasing data size.')
(job / 'accepted.json').write_text(json.dumps(actual, indent=2) + '\n')
PY
