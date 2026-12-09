#!/usr/bin/env bash
# Run after the one-time setup in README.md, from the CABP worktree root.
set -euo pipefail
replay=0
if [[ ${1:-} == --from-archive ]]; then
  replay=1
  shift
fi
rel=${1:?expected strong-bisim or branching-bisim}
d=${2:?expected data size}
w=${3:-1}
[[ $rel =~ ^(strong|branching)-bisim$ && $d =~ ^[1-9][0-9]*$ && $w =~ ^[1-9][0-9]*$ && $d -ge 2 ]]
stage="$PWD/.cache/cabp-generator"
historical="$stage/build-r11703"
if [[ ! -v MCRL2_ROOT && -x "$historical/build47/stage/bin/pbes2bes" ]]; then
  export MCRL2_ROOT="$historical/build47/stage"
  export LIBRARY_PATH="$historical/wheezy/usr/lib/x86_64-linux-gnu:$historical/wheezy/lib/x86_64-linux-gnu${LIBRARY_PATH:+:$LIBRARY_PATH}"
fi
for seconds in "${PBES_SECONDS:=600}" "${INSTANTIATE_SECONDS:=600}" "${PG2HOA_SECONDS:=600}" "${KNOR_SECONDS:=600}"; do
  [[ $seconds =~ ^[1-9][0-9]*$ && $seconds -le 1800 ]] || { echo "Stage deadlines must be 1..1800 seconds" >&2; exit 2; }
done
anchor=0
if [[ $w == 1 && ( $d == 2 || $d == 4 ) ]]; then
  anchor=1
elif (( replay )); then
  echo "Archive replay requires a manifest anchor" >&2
  exit 2
else
  bash "$0" "$rel" 2 1
  if [[ $rel == branching-bisim && $w == 1 ]]; then
    bash "$0" strong-bisim 2 1
    bash "$0" strong-bisim 4 1
  else
    bash "$0" "$rel" 4 1
  fi
fi
image=toinehartman/mcrl2@sha256:7a8a8e7cb62fef64e52280160557da0471739bc7f16c84190f0dce0ed6dd111e
job=$(mktemp -d "$stage/data$d-window$w-$rel.XXXXXX")
echo "Pilot directory $job"
printf '%s  %s\n' 5a5ffa4f67f17ba18f77a1ae4d3f554ec1c7f2a1d391c4dfea6471097d46708d "$stage/pg2hoa.py" \
  bddd57aba2cf84f1ce06e4c5c73624605efeee0fac62ce881fae7f870e44c7c6 "$stage/knor" | sha256sum -c -

host_stage() {
  local metric=$1 seconds=$2
  shift 2
  local measure=()
  if (( replay )) || [[ -n ${MCRL2_ROOT:-} ]]; then
    measure=(sh -c '
      group=/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)
      file=$1
      shift
      test -r "$group/memory.peak" || exit 1
      status=0
      "$@" || status=$?
      cat "$group/memory.peak" > "$file.peak_bytes" || exit 1
      cat "$group/memory.events" > "$file.memory.events" || exit 1
      exit "$status"
    ' sh "$job/$metric")
  fi
  systemd-run --user --scope -q -p MemoryMax=2G -p MemorySwapMax=0 -p CPUQuota=100% -p OOMPolicy=continue \
    "${measure[@]}" /usr/bin/time -f 'wall_seconds=%e peak_rss_kib=%M' -o "$job/$metric.time" \
    timeout -k 1 "$seconds" "$@"
}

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
mcrl_stage() (
  if [[ -z ${MCRL2_ROOT:-} ]]; then
    docker_stage "$@"
  else
    local metric=$1 seconds=$2
    shift 2
    cd "$job"
    host_stage "$metric" "$seconds" env PATH="$MCRL2_ROOT/bin:$PATH" \
      LD_LIBRARY_PATH="$MCRL2_ROOT/lib64:$MCRL2_ROOT/lib" TMPDIR="$job" REL="$rel" "$@"
  fi
)
if (( replay )); then
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts host_stage archive 180 python3 - "$job" "$d" "$w" "$rel" <<'PYARCHIVE'
import bz2, json, shutil, sys
from pathlib import Path
from gen_notebook_families import extract, sha256

job, d, w, rel = sys.argv[1:]
manifest = json.loads(Path('jupyter-examples/cabp/manifest.json').read_text())
game = next(g for g in manifest['games'] if (g['series'], g['data_size'], g['window_size']) ==
            (rel, int(d), int(w)))
member = game['original_member']
source = Path('.cache/notebook-family-sources') / Path(member).name
if not source.exists():
    source = Path(job) / Path(member).name
    extract(manifest['original_figshare_file'], member, source)
if sha256(source) != game['original_sha256']:
    sys.exit('Original Keiren member checksum mismatch')
with bz2.open(source, 'rb') as src, (Path(job) / 'game.gm').open('wb') as dst:
    shutil.copyfileobj(src, dst)
PYARCHIVE
else
  test "$(git -C "$stage/generator" rev-parse HEAD)" = c3579ea8c2e04f569efeaf96a07108b166fe2ffe
  git -C "$stage/generator" diff --quiet HEAD -- cases/equivchecking/specs
  host_stage specs 30 python3 - "$stage/generator" "$job" "$d" "$w" <<'PYSPECS'
from pathlib import Path
import runpy, sys
src, out = map(Path, sys.argv[1:3])
get = runpy.run_path(str(src / 'cases/equivchecking/specs/__init__.py'))['get']
for model in ('CABP', 'SWP'):
    spec = get(model).mcrl2(datasize=int(sys.argv[3]), capacity=1, windowsize=int(sys.argv[4]))
    (out / (model + '.mcrl2')).write_text(spec)
PYSPECS
  if [[ -n ${MCRL2_ROOT:-} ]]; then
    MCRL2_ROOT=$(realpath -e "$MCRL2_ROOT")
    for tool in mcrl22lps lpssuminst lpsbisim2pbes pbesconstelm pbes2bes; do
      test -x "$MCRL2_ROOT/bin/$tool"
    done
    if [[ -n ${MCRL2_RPM:-} ]]; then
      sha256sum "$MCRL2_RPM" > "$job/mcrl2-rpm.sha256"
    fi
  fi
  mcrl_stage pbes "$PBES_SECONDS" sh -ec '
    mcrl22lps --version > mcrl2.version
    for model in CABP SWP; do
      mcrl22lps -fnD "$model.mcrl2" "$model.raw.lps"
      lpssuminst -f "$model.raw.lps" "$model.lps"
    done
    lpsbisim2pbes -b"$REL" CABP.lps SWP.lps full.pbes
    pbesconstelm full.pbes game.pbes'
  if [[ -n ${MCRL2_ROOT:-} ]] && grep -Eq '^mcrl22lps mCRL2 toolset (201210|201707)\.1[ .]' "$job/mcrl2.version"; then
    compiler_env=()
    if grep -q '^mcrl22lps mCRL2 toolset 201707\.' "$job/mcrl2.version"; then
      : "${MCRL2_RPM:?201707.1 requires its official RPM for provenance}"
      read -r digest _ < "$job/mcrl2-rpm.sha256"
      [[ $digest == 4c45e5491b391ab528c61bd2ae6510b552e92324a67d96aa4c278e6cc3a4b388 ]] || { echo "201707.1 RPM checksum mismatch" >&2; exit 1; }
      # The 2017 preamble uses uintptr_t without including its header on modern GCC.
      compiler_env=("CXX=${CXX:-c++} -include cstdint")
    fi
    mcrl_stage instantiate "$INSTANTIATE_SECONDS" env "${compiler_env[@]}" MCRL2_COMPILEREWRITER="$MCRL2_ROOT/bin/mcrl2compilerewriter" \
      MCRL2_COMPILEDIR="$job" pbes2bes -s0 -rjittyc -opgsolver game.pbes game.gm
  else
    mcrl_stage instantiate "$INSTANTIATE_SECONDS" pbes2bes -s0 -rjitty -opgsolver game.pbes game.gm
  fi
fi

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$stage" host_stage pg2hoa "$PG2HOA_SECONDS" python3 -c \
  'from pg2hoa import ParityGame; import sys; ParityGame(sys.argv[1]).toHoa()' "$job/game.gm" > "$job/game.ehoa"
host_stage knor "$KNOR_SECONDS" "$stage/knor" --print-game "$job/game.ehoa" > "$job/game.pg"
host_stage hashes 120 sha256sum "$job/game.gm" "$job/game.ehoa" "$job/game.pg" > "$job/hashes"
host_stage zielonka 118 .cache/cabp/native-new/pg2adot --algorithm=zielonka --stats --format=winners "$job/game.pg" \
  > "$job/winners.json" 2> "$job/winner.log"

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts:jupyter-examples host_stage compare 120 python3 - "$job" "$d" "$w" "$rel" "$anchor" "$replay" <<'PY'
import bz2, json, os, re, sys
from collections import Counter
from pathlib import Path
from family_benchmarks import HERE, add_vertices, check_partition, load_winners, sha256
from gen_notebook_families import pg_metadata

def priority_counts(path):
    with (bz2.open if path.suffix == '.bz2' else open)(path, 'rb') as stream:
        return Counter(int(fields[1]) for line in stream
                       if (fields := line.split(None, 2)) and fields[0].isdigit())

job, d, w, rel, anchor, replay = sys.argv[1:]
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
local = replay == '1' or bool(os.environ.get('MCRL2_ROOT'))
if local:
    hashes = (job / 'hashes').read_text().splitlines()
    actual['gm_sha256'], actual['ehoa_sha256'] = [line.split()[0] for line in hashes[:2]]
    actual['priority_counts'] = priority_counts(job / 'game.pg')
    count = actual['vertices']
    report = json.loads((job / 'winners.json').read_bytes())
    won = [bytearray((count + 7) // 8) for _ in range(2)]
    for player in range(2):
        for field in ('regions', 'initial_won'):
            add_vertices(won[player], report[field][player], count)
    check_partition(won, bytes(len(won[0])), count)
    if not report['complete'] or actual['initial_winner'] != ('even' if won[0][0] & 1 else 'odd'):
        sys.exit('Incomplete or inconsistent Zielonka output')
    actual['won_even_odd'] = [sum(map(int.bit_count, side)) for side in won]
    actual['solve_seconds'] = report['solve_seconds']
print('Observed:', actual)
if game:
    doc = json.loads((directory / 'results-60s.json').read_text())
    ref = next(r for r in doc['references'] if r['game'] == game['id'])
    path = directory / ref['bitset_file']
    if sha256(path) != ref['bitset_sha256']:
        sys.exit('Reference checksum mismatch')
    even, odd = load_winners(path, game)
    expected = {key: game[key] for key in ('vertices', 'edges', 'raw_priorities', 'pg_sha256')}
    expected['initial_winner'] = 'even' if even[0] & 1 else 'odd'
    if local:
        fixture = directory / game['file']
        if sha256(fixture) != game['sha256']:
            sys.exit('Fixture checksum mismatch')
        expected['priority_counts'] = priority_counts(fixture)
        expected['won_even_odd'] = [sum(map(int.bit_count, side)) for side in (even, odd)]
        expected['ehoa_sha256'] = game['ehoa_sha256']
    differences = [key for key, value in expected.items() if actual[key] != value]
    if local:
        same_partition = won == [even, odd]
        if not same_partition:
            differences.append('winner_partition')
        rpm = job / 'mcrl2-rpm.sha256'
        comparison = dict(series=rel, data_size=int(d), capacity=1, window_size=int(w),
                          original_member=game['original_member'] if replay == '1' else None,
                          mcrl2=None if replay == '1' else (job / 'mcrl2.version').read_text().splitlines()[0],
                          rpm_sha256=rpm.read_text().split()[0] if rpm.exists() else None,
                          expected=expected, observed=actual, partition_equal=same_partition,
                          differences=differences)
        (job / 'comparison.json').write_text(json.dumps(comparison, indent=2) + '\n')
    if differences:
        sys.exit(f'Anchor mismatch in {", ".join(differences)}. Expected {expected}.')
receipt = 'archive-replay.json' if replay == '1' else 'accepted.json'
(job / receipt).write_text(json.dumps(actual, indent=2) + '\n')
PY

if (( !anchor )) && [[ -n ${MCRL2_ROOT:-} ]]; then
  host_stage compress 1800 bzip2 -9c "$job/game.pg" > "$job/game.pg.bz2"
fi
