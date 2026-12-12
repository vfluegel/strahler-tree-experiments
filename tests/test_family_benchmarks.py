"""Check bounded family reporting, fixture identity, and honest map coverage."""

import bz2
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'jupyter-examples'))
import family_benchmarks as family
import fixed_pair_maps as fixed
import cabp_sweep as cabp


@pytest.mark.parametrize('order', ['skip-chain', 'skip-chain-tab'])
def test_skip_chain_only_schedules_iterative_backends(order):
    assert order in family.SUPPORTED_ORDERS and order not in family.ORDERS
    methods = family.backends_for_order(order, family.BACKENDS)
    assert set(methods) == {'PM+iter', 'AD+iter', 'AD-sym+iter'}
    for backend in methods:
        command = family.solver_command(dict(build_dir='build', backend=backend, order=order), 'game.pg')
        assert '--search=' + order in command and '--iter-shave' in command


def test_min_t_binary_boundaries():
    for cap in range(22):
        for threshold in range(cap + 2):
            probes = []

            def probe(t):
                probes.append(t)
                return 'solved' if t >= threshold else 'unsolved'

            result = family.least_t(probe, cap, monotone=True)
            assert probes[0] == min(7, cap)
            assert len(set(probes)) == len(probes) <= 1 + max(min(cap, 7), cap - 7).bit_length()
            assert min(probes) >= 0 and max(probes) <= cap
            assert result == (dict(status='exact', lower=threshold, upper=threshold) if threshold <= cap
                              else dict(status='none', lower=cap + 1, upper=None))


@pytest.mark.parametrize('limit', (*family.RESOURCE_LIMITS, family.MEMORY))
def test_min_t_keeps_unresolved_bounds(limit):
    results = ['unsolved', limit, 'solved', 'solved']
    assert family.least_t(results.__getitem__, 3, True) == dict(status='interval', lower=1, upper=2)
    assert family.least_t([limit].__getitem__, 0, False) == dict(status='interval', lower=0, upper=None)


def test_min_t_checks_skipped_pre_fix_budgets():
    results = ['unsolved', 'solved', 'unsolved', 'unsolved', 'solved']
    assert family.least_t(results.__getitem__, 4, False) == dict(status='exact', lower=1, upper=1)


def test_min_t_finds_witness_above_limited_probe():
    for cap, mid in ((4, 2), (21, 7), (21, 15)):
        results = ['unsolved'] * mid + ['timeout'] + ['solved'] * (cap - mid)
        assert family.least_t(results.__getitem__, cap, True) == dict(status='interval', lower=mid, upper=mid + 1)


def test_cabp_memory_and_kernel_preflight():
    game = next(g for g in family.manifest('cabp')['games'] if g['id'] == cabp.BRANCH4)
    decision = family.memory_plan(game, 'AD-sym', 2, 21, 2)
    assert decision['outcome'] == family.MEMORY and decision['estimated_host_bytes'] > 2 * 1024**3
    stamp = dict(source_commit=family.CABP_HEAD, patch_sha256=family.HOST_DIAGNOSTICS)
    assert family.pm_kernel(stamp) == 'canonical-prefix'
    assert family.pm_kernel(dict(stamp, source_commit=family.CABP_PARENT)) == 'pre-canonical-prefix'
    assert family.pm_kernel(dict(stamp, patch_sha256='0' * 64, strpm_kernel='canonical-prefix')) == 'unspecified'
    assert family.sha256(ROOT / 'scripts/cabp-host-diagnostics.patch') == family.HOST_DIAGNOSTICS


@pytest.mark.parametrize('build', ['old', 'new'])
def test_cabp_symmetric_allocation_diagnostics(build, tmp_path):
    binary = cabp.CACHE / f'native-{build}' / 'pg2adot'
    if not binary.exists() or not shutil.which('prlimit'):
        pytest.skip('requires stamped CABP tools and Linux prlimit')
    game = tmp_path / 'game.pg'
    game.write_text(''.join(f'{v} {v % 4} 0 {v};\n' for v in range(32768)))
    missing = {'symmetric host copy', 'symmetric labels or region', 'symmetric positions or labelling'}
    # Leave successively more address space for the host copy, vertex labels and positions.
    for kib in range(8 * 1024, 40 * 1024, 256):
        run = subprocess.run(['prlimit', f'--as={kib * 1024}', '--', binary, '--algorithm=lifting-sym',
                              '--kary=255', game], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                             timeout=5)
        detail = run.stderr.partition('\n')[0]
        if detail.startswith('Solver failed: failed to allocate symmetric'):
            assert family.failure_outcome(run.returncode, run.stderr, False) == 'memory'
            missing.discard(detail.removeprefix('Solver failed: failed to allocate '))
        if not missing or run.returncode == 0:
            break
    assert not missing


@pytest.mark.parametrize('prefix', [
    'Solver failed: Even labelling verification failed: ', 'Solver failed: ',
    'Solver failed: Odd materialized tree verification failed: ',
    'Solver failed: round verification failed: ', 'Verification failed: ', 'Tree-relative verification failed: ',
])
@pytest.mark.parametrize(('diagnostic', 'expected'), [
    ('verifier out of memory: failed to compute a lazy attractor', 'memory'),
    ('certificate rejected: a lazy reach-through-safe condition fails', 'error'),
])
def test_cabp_verification_stderr(prefix, diagnostic, expected):
    stderr = f'{prefix}{diagnostic}\n'
    assert family.failure_outcome(4, stderr, False) == expected
    assert family.failure_outcome(4, stderr + 'Failed to allocate memory\n', False) == expected


@pytest.mark.parametrize(('reason', 'expected'), [
    ('Solver failed: symmetric separator violates its certificate bounds', 'error'),
    ('Solver failed: the Even and Odd dominions overlap', 'error'),
    ('Solver failed: the universal hosts left vertices unresolved', 'error'),
    ('Solver failed: Even materialization failed: a nonempty c+ fibre has an empty child core', 'error'),
    ('Verification failed: invalid shaved regions', 'error'),
    ('Verification failed: failed to allocate verifier sets', 'memory'),
    ('Solver failed: failed to allocate symmetric positions or labelling', 'memory'),
])
def test_cabp_native_errno_trailer(reason, expected):
    assert family.failure_outcome(4, f'{reason}\nFailed to allocate memory\n', False) == expected


def test_cabp_obstruction_premise_under_optimized_python(tmp_path):
    game = tmp_path / 'cycle.pg'
    game.write_text('parity 2;\n0 0 0 1;\n1 3 1 1;\n')
    checker = family.HERE / 'cabp/branching-data2-evidence/k2-obstruction.py'
    result = subprocess.run([sys.executable, '-O', checker, game], capture_output=True, text=True)
    assert result.returncode != 0 and 'Priority-zero premise fails on edge 1 -> 1' in result.stderr
    assert 'each cycle contains priority 0' not in result.stdout


def test_cabp_oink_records_require_one_verified_endpoint():
    verified = '[    1.00] solution verified (10 strategies).'
    pair = '[    0.90] Solved with k = 2, t = 1\n'
    fallback = ('strpm-simd exhausted representable parameters (k <= 2, t <= 7) with '
                '5 vertices unsolved; falling back to tangle learning.\n')
    outcome = lambda log: cabp.oink_outcome('strpm-simd', 0, False, log)
    assert outcome(pair + verified) == ('solved', [2, 1])
    assert outcome(fallback + verified) == ('verified fallback', None)
    for log in (pair, pair + pair + verified, pair + fallback + verified, pair.rstrip() + 'x\n' + verified):
        assert outcome(log) == ('error', None)
    assert cabp.oink_outcome('strpm', 0, False, fallback + verified) == ('error', None)
    assert cabp.oink_outcome('strpm', -9, True, '') == ('timeout', None)
    assert cabp.oink_outcome('strpm', -9, False, '') == ('error', None)
    assert cabp.oink_outcome('strpm', -6, False, 'std::bad_alloc') == ('memory', None)
    exhausted = '[    0.00] verification error: not every vertex is won'
    assert cabp.oink_outcome('strpm', 255, False, exhausted) == ('search exhausted', None)
    for solver, code, log in [('strpm-simd', 255, exhausted), ('strpm', 1, exhausted),
                              ('strpm', 255, pair + exhausted), ('strpm', 255, exhausted + ' correctly'),
                              ('strpm', 255, exhausted + '\nverification error: invalid strategy'),
                              ('strpm', 0, pair + verified + '\n' + exhausted)]:
        assert cabp.oink_outcome(solver, code, False, log) == ('error', None)


def test_cabp_oink_resume_requires_matching_finished_record(tmp_path, monkeypatch):
    calls = []

    def execute(command, game, out, err, *args, **kwargs):
        calls.append(command)
        out.write_text('verification error: not every vertex is won\n')
        err.write_text('')
        return SimpleNamespace(code=255, timed_out=False, peak_rss_mib=1)

    monkeypatch.setattr(cabp, 'CACHE', tmp_path)
    monkeypatch.setattr(cabp, 'execute', execute)
    args = ('new', ('oink', {'sha256': 'binary'}), dict(id='g', file='g.pg', sha256='game'), 'g.pg', 'strpm')
    assert cabp.oink_case(args) == 'search exhausted'
    path, = (tmp_path / 'runs').glob('*/*.json')
    record = json.loads(path.read_bytes())
    assert record['returncode'] == 255 and record['final_pair'] is None
    assert cabp.oink_case(args) == 'search exhausted' and len(calls) == 1
    for key in ('build_provenance', 'fixture_sha256', 'command', 'timeout_seconds', 'memory_gib', 'final_pair',
                'returncode', 'stdout', 'seconds'):
        path.write_text(json.dumps(dict(record, **{key: 'stale'})))
        calls.clear()
        assert cabp.oink_case(args) == 'search exhausted' and len(calls) == 1


@pytest.mark.parametrize(('stage', 'expected'), [
    (stage, ['decisive', 'threshold', 'oink', 'compare', 'adaptive-data2', 'adaptive-data4', 'generated'])
    for stage in (None, 'all', 'default')
] + [
    ('decisive', ['decisive']),
    ('target', ['threshold']), ('generated', ['generated']), ('oink', ['oink']), ('compare', ['compare']),
    ('adaptive', ['adaptive-data2', 'adaptive-data4']), ('min-t', ['min-t-new', 'min-t-old'])])
def test_cabp_launcher_stages(monkeypatch, stage, expected):
    calls = []
    shipped = family.manifest('cabp')['games']

    def native(builds, build, label, **options):
        calls.append(label)
        if label == 'threshold':
            assert options == dict(games=[cabp.BRANCH4], backends=['PM'], pairs=[(1, 0), (2, 7), (3, 7)])
        if label == 'min-t-old':
            assert options['backends'] == ['PM', 'PM+iter']
        if label.startswith('adaptive-data'):
            size = int(label.removeprefix('adaptive-data'))
            assert options['games'] == [g['id'] for g in shipped if g['data_size'] == size]
        return {'fixed_rows': []}

    def shipped_stage(label, games):
        assert games == shipped
        calls.append(label)

    def generated_stage(label, games):
        assert [g['data_size'] for g in games] == [5, 6, 8]
        assert all(g['generated'] and g['series'] == 'strong-bisim' for g in games)
        calls.append(label)

    monkeypatch.setattr(sys, 'argv', ['cabp'] + ([stage] if stage else []))
    monkeypatch.setattr(cabp, 'preflight', lambda: ({}, {}))
    monkeypatch.setattr(cabp, 'native_run', native)
    monkeypatch.setattr(cabp, 'decisive', lambda builds, games: generated_stage('decisive', games))
    monkeypatch.setattr(cabp, 'generated', lambda builds, oink, games, from_5: generated_stage('generated', games))
    monkeypatch.setattr(cabp, 'compare', lambda builds, games, target: shipped_stage('compare', games))
    monkeypatch.setattr(cabp, 'run_oink', lambda oink, games: shipped_stage('oink', games))
    cabp.main()
    assert calls == expected


@pytest.mark.parametrize('anchors,from_5', [([], False), ([2], False), ([2, 4], False), ([2, 4], True)])
def test_generated_cabp_stage(monkeypatch, tmp_path, anchors, from_5):
    catalog = family.manifest('cabp', include_generated=True)['games']
    new = [g for g in catalog if g.get('generated')]
    ids = [g['id'] for g in new]
    assert [g['data_size'] for g in new] == [5, 6, 8]
    assert family.manifest('cabp', ids)['games'] == new
    records, oink_tasks = {}, []

    def collect(name, build, *, output, seconds, memory_gib, **options):
        assert name == 'cabp' and (seconds, memory_gib) == (600, 2)
        assert build == cabp.CACHE / ('native-' + options['expected_build']['revision'])
        assert output.parent == tmp_path
        records[output.name] = options
        return {'fixed_rows': []}

    for size, name in family.CABP_ANCHORS.items():
        (tmp_path / name).write_text(json.dumps(dict(complete=size in anchors)))
    monkeypatch.setenv('CABP_OUTPUT_DIR', str(tmp_path))
    monkeypatch.setattr(family, 'run', collect)
    monkeypatch.setattr(cabp, 'PINS', tmp_path)
    monkeypatch.setattr(cabp, 'run_cases', lambda fn, tasks: oink_tasks.extend(tasks) or [])
    tools = {b: ('oink-' + b, {'build': b}) for b in ('old', 'new')}
    builds = {revision: dict(revision=revision) for revision in ('old', 'new')}
    cabp.decisive(builds, new)
    for label, build, backend, pairs in [('ad-sym', 'new', 'AD-sym', [(1, 0)]),
                                         ('pm-iter-new', 'new', 'PM+iter', [(2, 1)]),
                                         ('pm-iter-old', 'old', 'PM+iter', [(2, 0), (2, 1)])]:
        assert records.pop(f'decisive-{label}-600s.json') == dict(
            games=ids, backends=[backend], pairs=pairs, jobs=2, expected_build=builds[build])

    cabp.generated(builds, tools, new, from_5=from_5)
    if from_5:
        anchors = []
    suffix = 'after-' + '-'.join(map(str, anchors)) if anchors else 'from-5'
    adaptive = records.pop(f'generated-adaptive-{suffix}-600s.json')
    assert adaptive['games'] == ids and adaptive['cabp_anchors'] == anchors
    assert adaptive['orders'] == ('lexicographic', 'ratio', 'table', 'monotone-tab') and not adaptive['fixed']
    assert adaptive.get('backends', family.BACKENDS) == family.BACKENDS and adaptive['jobs'] == 2
    serial = records.pop('generated-zielonka-serial-600s.json')
    assert serial['games'] == ids and serial['jobs'] == 1 and set(serial['backends']) == set(family.BASELINES)
    assert serial['oink'] == cabp.CACHE / 'oink-new/oink' and serial['expected_build']['oink'] == tools['new'][1]
    assert not records
    assert {(b, g['id'], s) for b, _, g, _, s in oink_tasks} == {
        (b, gid, s) for b in tools for gid in ids for s in ('strpm', 'strpm-simd')}
    for build, tool, g, path, _ in oink_tasks:
        assert tool == tools[build] and Path(path).parent == tmp_path / 'fixtures' / g['sha256']
        assert family.sha256(path) == g['sha256']


def test_cabp_old_scan_requires_every_partial():
    head = dict(t=2)
    rows = [dict(t=t, outcome='unsolved') for t in range(3)]
    assert cabp.comparison_result(head, rows) == 'strict decrease'
    assert cabp.comparison_result(head, rows[1:]).startswith('open')
    rows[0]['outcome'] = 'timeout'
    assert cabp.comparison_result(head, rows).startswith('open')
    rows[2]['outcome'] = 'solved'
    assert cabp.comparison_result(head, rows).startswith('open')
    rows[0]['outcome'] = 'unsolved'
    assert cabp.comparison_result(head, rows).startswith('old also solves')
    rows[0]['outcome'], rows[2]['outcome'] = 'solved', 'timeout'
    assert cabp.comparison_result(head, rows).startswith('old also solves')


def test_cabp_compare_scans_only_through_a_fixed_head_witness(tmp_path, monkeypatch):
    calls = []

    def native(builds, build, label, *, backends, pairs, **options):
        calls.append((build, backends, pairs))
        return {'fixed_rows': [dict(k=k, t=t, outcome='timeout' if build == 'new' else 'unsolved') for k, t in pairs]}

    monkeypatch.setenv('CABP_OUTPUT_DIR', str(tmp_path))
    monkeypatch.setattr(cabp, 'native_run', native)
    target = {'fixed_rows': [dict(game=cabp.BRANCH4, backend='PM', k=2, t=7, outcome='solved')]}
    cabp.compare({}, [dict(id=cabp.BRANCH4, t_max=21)], target)
    assert sorted(calls) == [('new', ['PM+iter'], [(3, 1)]), ('old', ['PM'], [(2, t) for t in range(8)])]


@pytest.mark.parametrize('stage', ['oink', 'compare'])
@pytest.mark.parametrize('sig', [signal.SIGINT, signal.SIGTERM])
def test_cabp_pool_interrupt_reaps_active_cases(tmp_path, stage, sig):
    pytest.importorskip('ijson')
    directory = tmp_path / 'examples/cabp'
    directory.mkdir(parents=True)
    fixture = directory / 'small.pg'
    fixture.write_bytes((ROOT / 'tests/games/oink_search_limit.pg').read_bytes())
    games = [dict(g, file=fixture.name, sha256=family.sha256(fixture)) for g in family.manifest('cabp')['games']]
    (directory / 'manifest.json').write_text(json.dumps({'games': games}))
    build = tmp_path / 'native-new'
    build.mkdir()
    for name in ('pg2adot', 'pg2pmdot'):
        solver = build / name
        solver.write_text('#!/bin/sh\ncase "$1" in --help|--version) '
                          'echo "json --stats --no-verify zielonka strahler --k= --t= --repeat-fixed --iter-shave"; '
                          'exit 0;; esac\necho "$$" >> "$TEST_PIDS"\nexec sleep 12\n')
        solver.chmod(0o755)
        stamp = dict(sha256=family.sha256(solver), source_commit='a' * 40, patch_sha256='b' * 64)
        solver.with_suffix('.provenance.json').write_text(json.dumps(stamp))
    runner = """
import cabp_sweep as c, json, os
from pathlib import Path
c.CACHE = Path(os.environ['TEST_PIDS']).parent
c.PINS = c.CACHE / 'pins'
c.family.HERE = c.CACHE / 'examples'
c.CABP = c.family.HERE / 'cabp'
build = c.CACHE / 'native-new'
stamps = {p.stem.split('.')[0]: json.loads(p.read_bytes()) for p in build.glob('*.json')}
c.preflight = lambda: ({'new': stamps}, {'new': (build / 'pg2adot', stamps['pg2adot'])})
c.main()
"""
    pidfile = tmp_path / 'pids'
    env = dict(os.environ, TEST_PIDS=str(pidfile),
               PYTHONPATH=os.pathsep.join([str(family.HERE), os.environ.get('PYTHONPATH', '')]))
    with subprocess.Popen([sys.executable, '-c', runner, stage], env=env) as launcher:
        deadline = time.monotonic() + 8
        while launcher.poll() is None and time.monotonic() < deadline:
            if pidfile.exists() and len(pidfile.read_text().split()) == 2:
                break
            time.sleep(0.02)
        else:
            pytest.fail('Two active solves did not start')
        launcher.send_signal(sig)
        assert launcher.wait(timeout=3) != 0
    active = pidfile.read_text().split()
    assert len(active) == 2
    for pid in active:
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid), 0)
    assert not list(tmp_path.rglob('*-600s/*.json')) and not list(directory.glob('*-600s.json'))


@pytest.fixture
def pilot_tools(tmp_path, monkeypatch):
    cache = tmp_path / '.cache/cabp-generator'
    cache.mkdir(parents=True)

    def stub(path, body):
        path.write_text('#!/bin/sh\nset -eu\n' + body)
        path.chmod(0o755)

    stub(tmp_path / 'git', 'echo c3579ea8c2e04f569efeaf96a07108b166fe2ffe')
    stub(tmp_path / 'sha256sum', 'exit 0')
    stub(tmp_path / 'docker', """
case "$1" in
run)
    test "$2" = --name
    echo "$3" > container
    echo "${3##*-}" >> stages
    if [ "${3##*-}" = "$STALL" ]; then exec sleep 15; fi ;;
rm)
    test "$2" = -f && test "$3" = "$(cat container)"
    rm container ;;
*) exit 1 ;;
esac
""")
    stub(tmp_path / 'python3', 'if [ "$1" = -c ]; then echo pg2hoa >> stages; '
                               'if [ "$STALL" = pg2hoa ]; then exec sleep 15; fi; '
                               'elif [ "$2" != "$PWD/.cache/cabp-generator/generator" ]; then exec "$PYTHON" "$@"; fi')
    stub(tmp_path / 'systemd-run', 'while [ "$1" != /usr/bin/time ]; do shift; done\nexec "$@"')
    monkeypatch.setenv('PYTHON', sys.executable)
    monkeypatch.setenv('PATH', f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv('STALL', '')
    return stub


@pytest.mark.skipif(sys.platform != 'linux', reason='the generator pilot uses Linux and GNU coreutils')
@pytest.mark.parametrize(('stage', 'limit'), [('pbes', 'PBES_SECONDS'), ('instantiate', 'INSTANTIATE_SECONDS'),
                                               ('pg2hoa', 'PG2HOA_SECONDS'), ('knor', 'KNOR_SECONDS')])
def test_cabp_pilot_stops_at_stage_deadline(tmp_path, pilot_tools, stage, limit):
    pilot_tools(tmp_path / '.cache/cabp-generator/knor', 'echo knor >> stages\nexec sleep 15')
    script = cabp.CABP / 'generator-pilot.sh'
    env = dict(os.environ, STALL=stage, **{limit: '1'})
    run = subprocess.run(['bash', script, 'strong-bisim', '2'], env=env, cwd=tmp_path, timeout=6)
    assert run.returncode == 124
    stages = ['pbes', 'instantiate', 'pg2hoa', 'knor']
    assert (tmp_path / 'stages').read_text().split() == stages[:stages.index(stage) + 1]
    assert not (tmp_path / 'container').exists()


@pytest.mark.skipif(sys.platform != 'linux', reason='the generator pilot uses Linux and GNU coreutils')
@pytest.mark.parametrize(('rel', 'data', 'window', 'accepted'), [
    ('branching-bisim', 5, 1, 0), ('strong-bisim', 5, 1, 1), ('strong-bisim', 2, 2, 3),
])
def test_cabp_pilot_gates_new_cases(tmp_path, pilot_tools, rel, data, window, accepted):
    # Replay split games and winner logs through the pilot's real acceptance check.
    for directory in ('scripts', 'jupyter-examples'):
        (tmp_path / directory).symlink_to(ROOT / directory)
    if rel == 'strong-bisim':
        for d in (2, 4):
            (tmp_path / f'data{d}-window1-{rel}.pg.bz2').symlink_to(cabp.CABP / f'cabp-data{d}-{rel}.pg.bz2')
    pilot_tools(tmp_path / '.cache/cabp-generator/knor', """
job=$(basename "$(dirname "$2")")
fixture=${job%.*}.pg.bz2
if [ -f "$fixture" ]; then exec bzip2 -dc "$fixture"; fi
echo '0 1 1 0;'
""")
    binary = tmp_path / '.cache/cabp/native-new/pg2adot'
    binary.parent.mkdir(parents=True)
    (tmp_path / 'data4.winner').write_text('even' if accepted == 1 else 'odd')
    pilot_tools(binary, """
case "$4" in
    *data4-window1-*) winner=$(cat data4.winner) ;;
    *) winner=odd ;;
esac
echo "start: vertex=0 winner=$winner" >&2
""")
    run = subprocess.run(['bash', cabp.CABP / 'generator-pilot.sh', rel, str(data), str(window)],
                         cwd=tmp_path, capture_output=True, text=True, timeout=30)
    jobs = [Path(line.removeprefix('Pilot directory ')) for line in run.stdout.splitlines()
            if line.startswith('Pilot directory ')]
    expected = [f'data2-window1-{rel}', f'data4-window1-{rel}', f'data{data}-window{window}-{rel}']
    assert [job.name.split('.')[0] for job in jobs] == expected[:accepted + 1]
    if accepted < 2:
        assert run.returncode != 0 and 'Anchor mismatch' in run.stderr
        assert not (jobs[-1] / 'accepted.json').exists()
    else:
        assert run.returncode == 0, run.stderr
    assert all((job / 'accepted.json').is_file() for job in jobs[:accepted])


def test_fixed_reference_is_capped_cached_and_separate(monkeypatch):
    fixed._reference_winners.cache_clear()
    calls = []

    def run(command, **options):
        calls.append((json.loads(options['input']), options['timeout']))
        return SimpleNamespace(returncode=0, stdout=json.dumps(
            dict(outcome='solved', won_vertices=[[0], [1]])))

    monkeypatch.setattr(fixed.subprocess, 'run', run)
    for _ in range(2):
        result = fixed.reference_winners('game.pg', 2, 0.01, 2)
        assert result['outcome'] == 'solved' and 'seconds' in result
    assert len(calls) == 1
    request, timeout = calls[0]
    assert request['backend'] == 'reference' and request['memory_gib'] == 2
    assert timeout == 0.01
    fixed._reference_winners.cache_clear()


@pytest.mark.parametrize('changed', ['fixtures', 'jobs', 'lifting_backends', 'sidecar'])
def test_fixed_resume_rejects_changed_conditions(tmp_path, monkeypatch, changed):
    fixture = dict(file='game.pg', sha256='A')
    provenance = dict(library_sha256='library', worker_sha256='worker',
                      lifting_backends={'STRAHLER_AD_BACKEND': 'scalar'})
    monkeypatch.setattr(fixed, 'manifest', lambda: [fixture])
    monkeypatch.setattr(fixed, 'native_provenance', lambda: provenance)
    monkeypatch.setattr(fixed, 'measure', lambda *args: dict(outcome='unsolved', seconds=0))
    output = tmp_path / 'checkpoint.jsonl'
    walk = lambda measured, n, backend: measured(n, backend, 1, 0)
    fixed.run(walk, (4,), 60, 2, 1, output, ('PM',))
    if changed == 'fixtures':
        fixture['sha256'] = 'B'
    elif changed == 'lifting_backends':
        provenance['lifting_backends'] = {'STRAHLER_AD_BACKEND': 'packed'}
    elif changed == 'sidecar':
        output.with_suffix('.metadata.json').unlink()
    with pytest.raises((AssertionError, ValueError)):
        fixed.run(walk, (4,), 60, 2, 2 if changed == 'jobs' else 1, output, ('PM',))


@pytest.fixture
def case_request(tmp_path):
    pytest.importorskip('ijson')
    build = Path(os.environ.get('STRAHLER_BUILD_DIR', ROOT / 'build')).resolve()
    if not (build / 'pg2adot').exists():
        pytest.skip('Native CLI build needed for streaming benchmark checks')
    fixture = tmp_path / 'game.pg.bz2'
    fixture.write_bytes(bz2.compress((ROOT / 'tests/games/lifted_shape.pg').read_bytes()))
    if not (build / 'pg2adot.provenance.json').exists():
        # Meson's test builds supply the real CLIs; isolate the collector's manifest fixture.
        # The tree under test descends from the audited canonical-prefix commit, so stamp it as
        # that build; fixed (k, tmax) PM probes refuse any other kernel.
        stamped = tmp_path / 'tools'
        stamped.mkdir()
        for name in ('pg2adot', 'pg2pmdot'):
            (stamped / name).symlink_to(build / name)
            stamp = dict(sha256=family.sha256(build / name), source_commit=family.CABP_HEAD,
                         patch_sha256=hashlib.sha256(b'').hexdigest())
            (stamped / (name + '.provenance.json')).write_text(json.dumps(stamp))
        build = stamped
    return dict(path=str(fixture), game=dict(vertices=5, sha256=family.sha256(fixture)),
                build_dir=str(build), cache=str(tmp_path), memory_gib=2)


@pytest.mark.parametrize('backend', family.BACKENDS)
@pytest.mark.parametrize('order', family.ORDERS)
def test_streamed_cli_checks_all_wins_against_a_bounded_reference(case_request, backend, order, tmp_path):
    reference = tmp_path / 'winners.gz'
    truth = family.measure(dict(case_request, backend='reference', save_reference=str(reference)), 10)
    assert truth['outcome'] == 'solved' and truth['won'] == [5, 0]
    result = family.measure(dict(case_request, backend=backend, order=order, reference=str(reference)), 10)
    assert result['outcome'] == 'solved' and result['unresolved'] == 0
    assert result['independent_winner_check'] and result['native_verification']
    assert result['winner_sha256'] == truth['winner_sha256']
    if backend.startswith('PM'):
        assert sum(result['dispatch'].values()) > 0
    assert not list(tmp_path.glob('stage-*'))


def test_fixed_pm_policy_includes_all_shaving_rounds(case_request, tmp_path):
    reference = tmp_path / 'winners.gz'
    family.measure(dict(case_request, backend='reference', save_reference=str(reference)), 10)
    once = family.measure(dict(case_request, backend='PM', pair=[1, 0], reference=str(reference)), 10)
    repeated = family.measure(dict(case_request, backend='PM+iter', pair=[1, 0], reference=str(reference)), 10)
    assert once['outcome'] == 'unsolved' and once['unresolved'] > 0
    assert repeated['outcome'] == 'solved' and repeated['rounds'] == 2
    assert repeated['round_progress'] == [3, 2]
    assert once['independent_winner_check'] and repeated['won'] == [5, 0]


def test_reference_identity_and_partition_are_checked(tmp_path):
    game = dict(vertices=9, sha256='a' * 64)
    won = [bytes([255, 0]), bytes([0, 1])]
    family.check_partition(won, bytes(2), 9)
    path = tmp_path / 'reference.gz'
    family.save_winners(path, won, game)
    assert family.load_winners(path, game) == tuple(won)
    with pytest.raises(ValueError, match='different fixture'):
        family.load_winners(path, dict(game, sha256='b' * 64))
    with pytest.raises(ValueError, match='partition'):
        family.check_partition([b'\x01', b'\x01'], b'\x00', 1)
    with pytest.raises(ValueError, match='disagrees'):
        family.check_partition([b'\x01', b'\x00'], b'\x00', 1, [b'\x00', b'\x01'])


@pytest.fixture
def nester_workspace(tmp_path, monkeypatch):
    source = family.HERE / 'nester'
    directory = tmp_path / 'jupyter-examples/nester'
    directory.mkdir(parents=True)
    for path in [*source.glob('*.json'), *source.glob('Nestern=*.gm.bz2')]:
        (directory / path.name).symlink_to(path)
    monkeypatch.setattr(family, 'HERE', directory.parent)


@pytest.fixture
def cabp_workspace(tmp_path, monkeypatch):
    toy = family.manifest('nester')['games'][1]
    directory = tmp_path / 'jupyter-examples/cabp'
    directory.mkdir(parents=True)
    (directory / toy['file']).symlink_to(family.HERE / 'nester' / toy['file'])
    (directory / 'results-60s.json').write_text('{}')
    games = [dict(toy, id=f'cabp-{series}-data{d}', data_size=d, parameter=d, series=series,
                  generated=d > 4, fixed_map=False)
             for d in (2, 4, 5, 6, 8)
             for series in (('branching-bisim', 'strong-bisim') if d <= 4 else ('strong-bisim',))]
    monkeypatch.setattr(family, 'HERE', directory.parent)
    monkeypatch.setattr(family, 'manifest', lambda name, ids=None: family.select_games(
        dict(games=games if ids else [g for g in games if not g['generated']]), ids))
    return directory, games


@pytest.mark.parametrize('complete', [True, False])
def test_shipped_threshold_resumes_original_worker(case_request, cabp_workspace, worker_checkout, monkeypatch, complete):
    directory, _ = cabp_workspace
    monkeypatch.setattr(family, 'ROOT', worker_checkout)
    output = directory / 'threshold-600s.json'

    def run():
        return family.run('cabp', case_request['build_dir'], games=[cabp.BRANCH4], backends=['PM'],
                          pairs=[(1, 0), (2, 7), (3, 7)], output=output)

    saved = run()
    before_upgrade = output.read_bytes()
    bundle = saved['worker_bundle_sha256']
    original = directory.parents[1] / '.cache/family-benchmarks/workers' / bundle
    monkeypatch.setattr(family, 'SHIPPED_CABP_WORKER', (bundle, saved['worker_sha256']))
    monkeypatch.setattr(family, 'SHIPPED_CABP_PLAN', saved['pair_plan_sha256'])
    with (worker_checkout / family.WORKER_FILES[0]).open('a') as source:
        source.write('\n# Collector upgrade\n')
    measured = []
    measure = family.measure

    def observe(request, *args):
        measured.append((Path(request['worker_path']), request['pair']))
        return measure(request, *args)

    monkeypatch.setattr(family, 'measure', observe)
    if complete:
        original.rename(original.with_suffix('.offline'))
        assert run() == saved and output.read_bytes() == before_upgrade
        assert not measured
        saved['fixed_rows'].pop()
        output.write_text(json.dumps(saved))
        with pytest.raises(ValueError, match='missing requested pair'):
            run()
    else:
        saved['complete'] = False
        missing = saved['fixed_rows'].pop()
        output.write_text(json.dumps(saved))
        helper = original / family.WORKER_FILES[1]
        helper.chmod(0o644)
        helper_bytes = helper.read_bytes()
        helper.write_bytes(helper_bytes + b'\n')
        with pytest.raises(ValueError, match='Corrupt pinned worker bundle'):
            run()
        assert not measured and json.loads(output.read_bytes()) == saved
        helper.write_bytes(helper_bytes)
        resumed = run()
        assert measured == [(original / family.WORKER_FILES[0], (missing['k'], missing['t']))]
        assert resumed['complete'] and resumed['references'] == saved['references']
        assert resumed['fixed_rows'][:-1] == saved['fixed_rows']
        assert (resumed['worker_bundle_sha256'], resumed['worker_sha256']) == family.SHIPPED_CABP_WORKER


def test_generated_frontier_replays_shipped_strong_rows(case_request, cabp_workspace, monkeypatch):
    directory, games = cabp_workspace
    measure = family.measure
    measured = []

    def observe(request, seconds, cancellation):
        g, backend, order = request['game'], request['backend'], request.get('order')
        measured.append((g['data_size'], backend, order))
        limited = (g['series'] == 'branching-bisim' or
                   backend == 'PM' and (g['data_size'] == 4 or g['data_size'] == 2 and order == 'ratio') or
                   backend == 'AD-sym' and g['data_size'] == 6 and order == 'ratio')
        if backend != 'reference' and limited:
            return dict(outcome='timeout', seconds=seconds, timeout_seconds=seconds, memory_gib=2)
        return measure(request, seconds, cancellation)

    monkeypatch.setattr(family, 'measure', observe)
    options = dict(backends=['PM', 'AD-sym'], orders=['lexicographic', 'ratio'], fixed=False)
    for size, name in family.CABP_ANCHORS.items():
        family.run('cabp', case_request['build_dir'], games=[g['id'] for g in games if g['data_size'] == size],
                   output=directory / name, **options)
    measured.clear()
    output = directory / 'generated.json'
    options.update(games=[g['id'] for g in games if g['generated']], cabp_anchors=[2, 4], output=output)
    doc = family.run('cabp', case_request['build_dir'], **options)
    assert sorted(measured) == sorted([(d, 'reference', None) for d in (5, 6, 8)] +
                                      [(d, 'AD-sym', 'lexicographic') for d in (5, 6, 8)] +
                                      [(d, 'AD-sym', 'ratio') for d in (5, 6)])
    for row in doc['rows']:
        if row['backend'] == 'PM':
            size = 2 if row['order'] == 'ratio' else 4
            assert row['outcome'] == 'not measured' and row['frontier'] == f'cabp-strong-bisim-data{size}'
    assert family.recorded('cabp', output)[1] == doc
    measured.clear()
    assert family.run('cabp', case_request['build_dir'], **options) == doc and not measured
    anchor = directory / family.CABP_ANCHORS[2]
    with anchor.open('a') as stream:
        stream.write('\n')
    with pytest.raises(ValueError, match='anchor checksum'):
        family.recorded('cabp', output)
    with pytest.raises(ValueError, match='Resume mismatch: frontier anchors'):
        family.run('cabp', case_request['build_dir'], **options)
    incompatible = json.loads(anchor.read_bytes())
    incompatible['worker_sha256'] = '0' * 64
    anchor.write_text(json.dumps(incompatible))
    with pytest.raises(ValueError, match='Incompatible frontier anchor'):
        family.run('cabp', case_request['build_dir'], **options)


def test_workers_read_recorded_fixture_after_checkout_replacement(case_request, tmp_path, nester_workspace, monkeypatch):
    game = family.manifest('nester')['games'][0]
    source = family.HERE / 'nester' / game['file']
    paths = {}
    measure = family.measure

    def observe(request, *args):
        paths[request['backend']] = Path(request['path'])
        if request['backend'] == 'reference':
            source.unlink()  # Replace only the test checkout's symlink.
            source.symlink_to(source.with_name('Nestern=2.gm.bz2'))
        return measure(request, *args)

    monkeypatch.setattr(family, 'measure', observe)
    doc = family.run('nester', case_request['build_dir'], games=[game['id']], backends=['PM'],
                     pairs=[(1, 0)], output=tmp_path / 'pairs.json')
    pinned = tmp_path / '.cache/family-benchmarks' / doc['pinned_fixtures'][game['id']]
    assert paths == {'reference': pinned, 'PM': pinned}
    assert pinned.parent.name == family.sha256(pinned) == game['sha256']
    with pytest.raises(ValueError, match='Manifest SHA mismatch'):
        family.pin_file(source, pinned, game['sha256'], 0o444)


def test_explicit_pairs_resolve_each_game_and_resume(case_request, tmp_path, nester_workspace):
    output = tmp_path / 'pairs.json'
    options = dict(games=['Nester-1', 'Nester-2'], backends=['AD-sym', 'PM+iter'],
                   pairs=[family.parse_pair(p) for p in ('2:tmax', '2:4')], jobs=1, output=output)
    result = family.run('nester', case_request['build_dir'], **options)
    assert result['rows'] == result['followup_rows'] == []
    assert {(r['game'], r['backend'], r['k'], r['t']) for r in result['fixed_rows']} == {
        (game, backend, 2, t) for game, ts in [('Nester-1', [4]), ('Nester-2', [4, 8])]
        for backend in options['backends'] for t in ts}
    assert all(r['independent_winner_check'] for r in result['fixed_rows'] if r['outcome'] != family.DOMINATED)
    assert any(r['outcome'] == family.DOMINATED for r in result['fixed_rows'])
    repeated = next(r for r in result['fixed_rows'] if (r['game'], r['backend'], r['t']) == ('Nester-2', 'PM+iter', 8))
    assert repeated['outcome'] == 'solved' and repeated['round_progress'] == [286, 79]
    assert family.recorded('nester', output)[1] == result
    assert family.run('nester', case_request['build_dir'], **options) == result


def test_filtered_adaptive_frontiers(case_request, tmp_path, nester_workspace):
    output = tmp_path / 'frontier.json'
    family.run('nester', case_request['build_dir'], seconds=0.001, output=output, fixed=False,
               games=['Nester-3', 'Nester-2'], backends=['PM', 'AD'], orders=['monotone-tab', 'table'])
    _, checked = family.recorded('nester', output)
    assert len(checked['rows']) == 8
    for row in checked['rows']:
        if row['game'] == 'Nester-2':
            assert row['outcome'] == 'timeout'
        else:
            assert row['outcome'] == 'not measured' and row['frontier'] == 'Nester-2'


@pytest.mark.parametrize(('gid', 'backend'), [('Nester-2', 'PM+iter'), ('Nester-4', 'AD-sym+iter')])
def test_fixed_iter_partial_requires_terminal_stall(case_request, tmp_path, nester_workspace, gid, backend):
    output = tmp_path / 'partial.json'
    options = dict(games=[gid], backends=[backend], pairs=[(1, 0)], output=output)
    doc = family.run('nester', case_request['build_dir'], **options)
    row, = doc['fixed_rows']
    won = sum(row['won'])
    assert row['outcome'] == 'unsolved' and won > 0 and row['round_progress'] == [won, 0]
    doc['complete'] = False
    for progress in ([won], [0], None):
        row['rounds'] = 1
        if progress is None:
            del row['round_progress']
        else:
            row['round_progress'] = progress
        output.write_text(json.dumps(doc))
        with pytest.raises(ValueError, match='terminal round'):
            family.run('nester', case_request['build_dir'], **options)


def test_oink_solution_checks_original_ids_and_timing(tmp_path):
    game = dict(id='test', vertices=3, sha256='fixture')
    reference, solution = tmp_path / 'wins.gz', tmp_path / 'game.sol'
    family.save_winners(reference, [b'\x05', b'\x02'], game)
    solution.write_text('paritysol 3;\n0 0 2;\n1 1;\n2 0 0;\n')
    log = 'solving took 0.000123 sec.\ntotal solving time: 0.000456 sec.\nsolution verified (2 strategies).'
    result = family.reduce_oink(solution, log, game, reference)
    assert result['won'] == [2, 1] and result['independent_winner_check']
    assert family.oink_times(log) == dict(oink_solve_seconds=0.000123, oink_total_solve_seconds=0.000456)
    row = dict(result, backend='zielonka@oink', seconds=0.1, native_cli_seconds=0.01)
    for solve, total in [(None, None), (float('nan'), 0.001), (0.002, 0.001), (0.001, float('inf')), (0, 0.1)]:
        with pytest.raises(ValueError, match='Oink solver timings'):
            family.validate_result(dict(row, oink_solve_seconds=solve, oink_total_solve_seconds=total), game, ('solved',))
    solution.write_text('paritysol 3;\n0 1;\n1 0;\n2 0;\n')
    with pytest.raises(ValueError, match='disagrees'):
        family.reduce_oink(solution, log, game, reference)


def test_grid_does_not_infer_a_solve_from_a_timeout():
    rows = []
    def measured(k, t):
        row = dict(k=k, t=t, outcome='timeout' if (k, t) == (1, 0) else
                   'solved' if (k, t) == (2, 1) else 'unsolved')
        rows.append(row)
        return row
    family.measured_grid(measured, 2, 2)
    assert {(r['k'], r['t']) for r in rows} == {(1, 0), (1, 1), (1, 2), (2, 0), (2, 1)}
    assert family.pareto(rows)[:2] == ([(2, 1)], [])


def test_pinned_family_bounds_and_separate_relations():
    cabp = family.manifest('cabp')
    assert len(cabp['games']) == 4
    assert [g['id'] for g in cabp['games'] if g['in_v2026_selection']] == ['cabp-branching-bisim-data2']
    assert {g['parameter'] for g in cabp['games']} == {2, 4}
    assert {g['series'] for g in cabp['games']} == {'branching-bisim', 'strong-bisim'}
    assert all(g['AD_height'] == [2, 2] and g['PM_depth'] == [1, 2] for g in cabp['games'])
    anchor = cabp['games'][0]
    assert anchor['pg_sha256'] == family.sha256(ROOT / 'examples/cabp_swp.ehoa.pg')
    assert not next(g for g in cabp['games'] if g['id'] == 'cabp-branching-bisim-data4')['source_in_v2026_repository']
    ladders = family.manifest('ladder')['games']
    assert len(ladders) == 9 and ladders[0]['parameter'] == 100 and ladders[-1]['parameter'] == 50000
    assert all(g['vertices'] == 2 * g['parameter'] and g['edges'] == 4 * g['parameter'] for g in ladders)
    assert [g['parameter'] for g in ladders if g['fixed_map']] == [100, 50000]


def test_recursive_ladder_generator_matches_the_archived_games():
    import importlib.util
    sys.path.insert(0, str(ROOT / 'scripts'))
    spec = importlib.util.spec_from_file_location('gen_notebook_families', ROOT / 'scripts/gen_notebook_families.py')
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    info = family.manifest('recursiveladder')
    assert [g['parameter'] for g in info['games']] == [2, 4, 8, 16, 32, 64, 100, 200, 300]
    assert [g['parameter'] for g in info['games'] if g['fixed_map']] == [32, 100]
    assert info['reference_algorithm'] == 'zielonka-sym'

    def graph(text):
        return {int(fields[0]): (int(fields[1]), int(fields[2]),
                                 frozenset(map(int, fields[3].split(','))))
                for line in text.splitlines()
                if (fields := line.split()) and fields[0].isdigit()}

    for game in info['games']:
        n = game['parameter']
        expected = graph(bz2.decompress((family.HERE / 'recursiveladder' / game['file']).read_bytes()).decode())
        generated = graph(generator.recursive_ladder(n))
        assert generated == expected
        assert len(expected) == 5 * n
        assert sum(len(v[2]) for v in expected.values()) == 11 * n - 3
        assert game['generated'] == (n not in (100, 200))
    with pytest.raises(ValueError):
        generator.recursive_ladder(0)


def test_symmetric_reference_is_supported(case_request, tmp_path):
    reference = tmp_path / 'symmetric-winners.gz'
    result = family.measure(dict(case_request, backend='reference',
                                 reference_algorithm='zielonka-sym', save_reference=str(reference)), 10)
    assert result['outcome'] == 'solved' and result['won'] == [5, 0]
    assert reference.is_file()


@pytest.mark.parametrize('damage', ['pair', 'parameter', 'height', 'status', 'range'])
def test_fixed_recordings_reject_inconsistent_requested_hosts(damage):
    info = family.manifest('cabp')
    document = json.loads((family.HERE / 'cabp/results-60s.json').read_text())
    row = next(r for r in document['fixed_rows'] if r['backend'] == 'PM+iter' and r['outcome'] == 'solved')
    game = next(g for g in info['games'] if g['id'] == row['game'])
    family.validate_fixed_row(row, game, require_progress=False)
    if damage == 'pair':
        row['final_pair'] = [1, 0]
    elif damage == 'parameter':
        row['parameters'][0]['k'] = 0
    elif damage == 'height':
        row['parameters'][0]['depth'] += 1
    elif damage == 'status':
        row['outcome'] = 'error'
    else:
        row['t'] = game['t_max'] + 1
    with pytest.raises(ValueError):
        family.validate_fixed_row(row, game, require_progress=False)


def test_published_family_evidence_includes_all_cases_and_fixed_followups():
    from fixed_pair_maps import embedding_source
    for name in ('cabp', 'ladder', 'recursiveladder'):
        info, document = family.recorded(name)
        if name == 'recursiveladder':
            assert [r['game'] for r in document['references'] if r['outcome'] != 'solved'] == [
                'recursiveladder-200', 'recursiveladder-300']
        else:
            assert all(r['outcome'] == 'solved' for r in document['references'])
        assert len(document['rows']) == len(info['games']) * len(family.BACKENDS) * len(family.ORDERS)
        for game in info['games']:
            for backend in family.FIXED_BACKENDS:
                if not backend.startswith('AD'):
                    continue
                cells = [r for r in document['fixed_rows']
                         if (r['game'], r['backend']) == (game['id'], backend)]
                solved = {(r['k'], r['t']) for r in cells if r['outcome'] == 'solved'}
                assert all(embedding_source(solved, r['k'], r['t']) is None
                           for r in cells if r['outcome'] == 'unsolved')
        if name == 'cabp':
            assert {(r['k'], r['t']) for r in document['followup_rows']} == {(3, 5), (3, 7)}
            assert all(r['outcome'] == 'solved' for r in document['followup_rows'])
        elif name == 'ladder':
            assert all(r['outcome'] == 'solved' for r in document['rows'])
            assert all(r['final_pair'] == [1, 0] for r in document['fixed_rows'])
        else:
            largest = [r for r in document['rows'] if r['game'] == 'recursiveladder-300']
            assert any(r['backend'] == 'PM' and r['order'] == 'table' and r['outcome'] == 'solved'
                       for r in largest)


def test_alternate_budget_cannot_delete_a_published_reference(case_request, tmp_path, monkeypatch):
    """A timed-out oracle in a new recording must leave old evidence intact."""
    directory = tmp_path / 'cabp'
    directory.mkdir()
    fixture = directory / 'game.pg.bz2'
    fixture.write_bytes(Path(case_request['path']).read_bytes())
    game = dict(case_request['game'], id='toy', file=fixture.name, series='toy', parameter=1,
                fixed_map=False)
    monkeypatch.chdir(tmp_path)  # Meson also runs tests outside the checkout.
    monkeypatch.setattr(family, 'HERE', tmp_path)
    monkeypatch.setattr(family, 'manifest', lambda *args: dict(games=[game]))

    def measured(request, seconds, cancellation):
        result = dict(outcome='timeout', seconds=seconds, timeout_seconds=seconds, memory_gib=2)
        if request['backend'] == 'reference' and seconds == 60:
            family.save_winners(request['save_reference'], [bytes([31]), bytes([0])], game)
            result.update(outcome='solved', rounds=1, native_cli_seconds=0.1, won=[5, 0], unresolved=0, native_verification=True,
                          independent_winner_check=False, winner_sha256=[family.winner_digest(range(5)), family.winner_digest([])])
        return result

    monkeypatch.setattr(family, 'measure', measured)
    first = family.run('cabp', case_request['build_dir'], seconds=60)
    saved = directory / first['references'][0]['bitset_file']
    original = saved.read_bytes()
    second = family.run('cabp', case_request['build_dir'], seconds=1, output=directory / 'short.json')
    assert second['references'][0]['outcome'] == 'timeout'
    assert saved.read_bytes() == original
    assert not list(saved.parent.glob('.winners-*'))
    with pytest.raises(ValueError, match='jobs'):
        family.run('cabp', case_request['build_dir'], seconds=60, jobs=1)
    import ijson
    with monkeypatch.context() as context:
        context.setattr(ijson, '__version__', 'different-parser')
        with pytest.raises(ValueError, match='ijson_version'):
            family.run('cabp', case_request['build_dir'], seconds=60)
    saved.write_bytes(b'corrupt reference')
    with pytest.raises(ValueError, match='checksum'):
        family.run('cabp', case_request['build_dir'], seconds=60)
    saved.write_bytes(original)
    saved.unlink()
    with pytest.raises(FileNotFoundError):
        family.run('cabp', case_request['build_dir'], seconds=60)


def test_nester_mu_manifest_and_maps():
    keiren = family.manifest('nester')['games']
    games = family.manifest('nester-mu')['games']
    assert [g['id'] for g in games] == [f'Nester-mu-{n}' for n in range(1, 8)]
    assert [g['formula'] for g in games] == [f'#nester({n})' for n in range(1, 8)]
    assert all(g['series'] == 'nester-mu' and g['vertices'] != k['vertices'] and g['sha256'] != k['sha256']
               for g, k in zip(games, keiren))
    assert [(g['n'], g['fixed_k_max'], g['fixed_t_max']) for g in games if g['fixed_map']] == [(4, 6, 6), (5, 6, 6)]
    assert [g['n'] for g in games if 'bitset_file' in g] == [1, 2, 3]


def test_nester_mu_small_fixed_map(case_request):
    game, = family.manifest('nester-mu', ['Nester-mu-2'])['games']
    directory = family.HERE / 'nester-mu'
    request = dict(case_request, game=game, backend='PM+iter', path=str(directory / game['file']),
                   reference=str(directory / game['bitset_file']))
    rows = []

    def probe(k, t):
        row = dict(k=k, t=t, **family.measure(dict(request, pair=(k, t)), 2))
        assert row['independent_winner_check']
        rows.append(row)
        return row

    family.measured_grid(probe, 2, 1)
    assert 'Nester-mu-2' in fixed.grid_svg(game['label'], rows, 2, 1)


@pytest.fixture
def nester_mu_workspace(tmp_path, monkeypatch):
    source = family.HERE / 'nester-mu'
    directory = tmp_path / 'jupyter-examples/nester-mu'
    directory.mkdir(parents=True)
    info = json.loads((source / 'plain-manifest.json').read_bytes())
    game = info['games'][0]
    (directory / 'plain-manifest.json').write_text(json.dumps(dict(info, games=[game])))
    (directory / game['file']).symlink_to(source / game['file'])
    (directory / 'references').mkdir()
    (directory / game['bitset_file']).symlink_to(source / game['bitset_file'])
    monkeypatch.setattr(family, 'HERE', directory.parent)
    return directory


@pytest.mark.parametrize(('order', 'backend'), [('table', 'AD-sym'), ('skip-chain-tab', 'AD-sym+iter')])
def test_nester_mu_exclusion_keeps_original_witnesses(nester_mu_workspace, case_request, order, backend):
    directory = nester_mu_workspace
    args = ('nester-mu', case_request['build_dir'])
    limits = dict(seconds=2, jobs=1, backends=[backend])
    pairs = [(3, 'tmax')]
    first = directory / 'standalone.json'
    original = family.run(*args, **limits, pairs=pairs, output=first)
    assert original['witness_recording_sha256'] == {} and original['fixed_rows'][0]['outcome'] == 'solved'
    minute = directory / 'results-60s.json'
    family.run(*args, **limits, orders=[order], fixed=False, output=minute)
    assert family.recorded('nester-mu', first)[1] == original
    plan = family.run(*args, **limits, pairs=pairs, plan_only=True, output=directory / 'next.json')
    decision, = plan.values()
    assert decision['outcome'] == family.DOMINATED and decision['source']['sha256'] == family.sha256(minute)
    next_run = directory / 'next.json'
    dominated = family.run(*args, **limits, pairs=pairs, output=next_run)
    assert family.recorded('nester-mu', next_run)[1] == dominated
    assert family.run(*args, **limits, pairs=pairs, output=next_run) == dominated

    # Even a matching pin cannot turn an invalid recording into solve evidence.
    valid = minute.read_bytes()
    for field, error in [('native_verification', 'verification'), ('unresolved', 'unresolved'),
                         ('winner_sha256', 'Winner mismatch')]:
        changed = json.loads(valid)
        row, = changed['rows']
        if field == 'winner_sha256':
            row[field] = ['0' * 64] * 2
        else:
            del row[field]
        minute.write_text(json.dumps(changed))
        with pytest.raises(ValueError, match=error):
            family.run(*args, **limits, pairs=pairs, plan_only=True, output=directory / 'plan.json')
        with pytest.raises(ValueError, match='Witness recording mismatch'):
            family.recorded('nester-mu', next_run)
        repinned = json.loads(json.dumps(dominated))
        digest = family.sha256(minute)
        repinned['witness_recording_sha256'][minute.name] = digest
        repinned['fixed_rows'][0]['source']['sha256'] = digest
        bad = directory / 'repinned.json'
        bad.write_text(json.dumps(repinned))
        with pytest.raises(ValueError, match=error):
            family.recorded('nester-mu', bad)


def test_nester_mu_pm_exclusion_build(case_request, nester_mu_workspace):
    build = Path(case_request['build_dir'])
    output = nester_mu_workspace / 'fixed-tmax.json'
    options = dict(games=['Nester-mu-1'], backends=['PM'], pairs=[(2, 'tmax')],
                   seconds=2, jobs=1, output=output)
    stamp = json.loads((build / 'pg2pmdot.provenance.json').read_bytes())
    if family.pm_kernel(stamp) != 'canonical-prefix':
        with pytest.raises(ValueError, match='audited canonical-prefix'):
            family.run('nester-mu', build, **options)
        assert not output.exists()
        return
    doc = family.run('nester-mu', build, **options)
    assert family.recorded('nester-mu', output)[1] == doc
    doc['build_provenance']['pg2pmdot']['source_commit'] = family.CABP_PARENT
    for label in ('pre-canonical-prefix', 'canonical-prefix'):
        doc['strpm_kernel'] = label
        output.write_text(json.dumps(doc))
        with pytest.raises(ValueError, match='audited canonical-prefix'):
            family.recorded('nester-mu', output)


def test_optional_nester_mu_recording(tmp_path):
    path = tmp_path / 'checkpoint.json'
    assert family.recorded('nester-mu', path, optional=True) is None
    path.write_text('{"complete": false}')
    assert family.recorded('nester-mu', path, optional=True) is None
    path.write_text('{"complete": true, "family": "nester"}')
    with pytest.raises(ValueError, match='wrong-family'):
        family.recorded('nester-mu', path, optional=True)


def test_nester_exclusion_plan_accounts_for_every_case():
    from family_pair_plan import host_size, pair_plan
    # Native pg2adot --stats on Nester-3 at (3,3).
    assert [host_size(3, 3, h) for h in (8, 7)] == [9360, 5801]
    games = family.manifest('nester')['games'][2:6]
    explicit = {(g['id'], b): [(k, g['t_max']) for k in (2, 3)] for b in family.FIXED_BACKENDS for g in games}
    stamp = dict(source_commit=family.CABP_HEAD, patch_sha256=family.HOST_DIAGNOSTICS)
    plan = pair_plan(family.HERE / 'nester', games, explicit, 2, pm_stamp=stamp)
    assert len(plan) == 32
    assert {key[:3] for key, d in plan.items() if 'outcome' not in d} == {
        (f'Nester-{n}', backend, k) for n, backend, ks in [
            (3, 'PM', [2, 3]), (3, 'PM+iter', [2]), (4, 'AD-sym', [2]), (4, 'PM', [2, 3]),
            (4, 'PM+iter', [2]), (5, 'PM', [2, 3]),
            (5, 'PM+iter', [2, 3]), (6, 'PM', [2, 3]), (6, 'PM+iter', [2, 3])] for k in ks}
    assert sum(d.get('outcome') == family.MEMORY for d in plan.values()) == 6
    for backend in ('AD-sym', 'AD-sym+iter'):
        assert plan['Nester-5', backend, 2, 15]['outcome'] == family.MEMORY
    for (gid, backend, k, t), decision in plan.items():
        if decision.get('outcome') == family.DOMINATED:
            src = decision['source']
            path = family.HERE / 'nester' / src['file']
            group, i = src['row'].split('/')
            witness = json.loads(path.read_text())[group][int(i)]
            assert family.sha256(path) == src['sha256']
            assert witness['backend'] == backend and witness['outcome'] in ('solved', 'complete')
            assert src['required_k'] <= k
    larger = pair_plan(family.HERE / 'nester', games[-1:], explicit, 16)
    assert 'outcome' not in larger['Nester-6', 'AD-sym', 2, 17]


def test_optimized_resume_rejects_bad_partial_checkpoint(case_request, tmp_path, worker_checkout, nester_workspace):
    output = tmp_path / 'pairs.json'
    command = [sys.executable, '-O', str(worker_checkout / family.WORKER_FILES[0]),
               'run', '--family', 'nester', '--build-dir', case_request['build_dir'], '--games', 'Nester-2',
               '--backends', 'PM', 'PM+iter', '--pairs-only', '--pairs', '2:8', '--output', str(output)]
    subprocess.run(command, check=True, capture_output=True)
    original = output.read_text()
    rows = {r['backend']: r for r in json.loads(original)['fixed_rows']}
    assert rows['PM']['unresolved'] == 79 and rows['PM+iter']['round_progress'] == [286, 79]
    for damage, expected in [('budget', 'timeout_seconds'), ('binary', 'binary_sha256'), ('counts', 'unresolved'),
                             ('limits', 'Row limits'), ('duplicate', 'Duplicate'), ('pair', 'requested pair'),
                             ('verify', 'verification'), ('timeout', 'deadline'), ('rounds', 'round count'),
                             ('missing rounds', 'round count'), ('bundle', 'worker_bundle_sha256'),
                             ('relabeled', 'Plain fixed'), ('plain rounds', 'Plain fixed'),
                             ('plain progress', 'Plain fixed')]:
        doc = json.loads(original)
        doc['complete'] = False
        row = next(r for r in doc['fixed_rows'] if r['backend'] == 'PM+iter')
        changed_command = [*command, '--seconds', '120'] if damage == 'budget' else command
        if damage == 'binary':
            doc['binary_sha256']['pg2adot'] = '0' * 64
        elif damage == 'counts':
            row.update(outcome='solved', won=[21, 0], unresolved=1)
        elif damage == 'limits':
            row['memory_gib'] += 1
        elif damage == 'duplicate':
            doc['fixed_rows'].append(row)
        elif damage == 'pair':
            row['t'] = 2
        elif damage == 'verify':
            row['native_verification'] = False
        elif damage == 'timeout':
            limited = {k: row[k] for k in ('game', 'backend', 'order', 'k', 't', 'estimated_host_bytes',
                                            'timeout_seconds', 'memory_gib')}
            doc['fixed_rows'] = [dict(limited, seconds=0, outcome='timeout')]
        elif damage == 'rounds':
            row['rounds'] = 0
        elif damage == 'missing rounds':
            del row['rounds']
        elif damage == 'bundle':
            del doc['worker_bundle_sha256']
        elif damage in ('relabeled', 'plain rounds', 'plain progress'):
            doc['fixed_rows'] = [row]
            row['backend'] = 'PM'
            if damage == 'plain rounds':
                del row['round_progress']
            elif damage == 'plain progress':
                row['rounds'] = 1
        output.write_text(json.dumps(doc))
        before = output.read_bytes()
        result = subprocess.run(changed_command, capture_output=True, text=True)
        assert result.returncode and expected in result.stderr
        assert output.read_bytes() == before


def test_concurrent_collectors_serialize_before_first_checkpoint(case_request, tmp_path):
    output = tmp_path / 'shared.json'
    command = [sys.executable, str(family.ROOT / family.WORKER_FILES[0]), 'run', '--family', 'nester',
               '--build-dir', case_request['build_dir'], '--games', 'Nester-1', '--backends', 'PM+iter',
               '--pairs-only', '--pairs', '1:0', '--output', str(output)]
    processes = [subprocess.Popen([*command, '--seconds', str(s)], text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for s in (10, 11)]
    logs = [p.communicate(timeout=20) for p in processes]
    assert sorted(p.returncode for p in processes) == [0, 1]
    assert sum('reference: solved' in out for out, _ in logs) == 1
    assert sum('Resume mismatch: timeout_seconds' in err for _, err in logs) == 1
    doc = family.recorded('nester', output)[1]
    assert len(doc['fixed_rows']) == len(doc['references']) == 1


@pytest.mark.skipif(not Path('/proc/thread-self/children').exists(), reason='needs Linux process groups in /proc')
@pytest.mark.parametrize(('sig', 'in_pool'), [(signal.SIGTERM, False), (signal.SIGINT, True)])
def test_interrupted_workers_are_reaped_before_unlock(case_request, worker_checkout, nester_workspace, sig, in_pool):
    output = worker_checkout / 'interrupted.json'
    command = [sys.executable, str(worker_checkout / family.WORKER_FILES[0]), 'run', '--family', 'nester',
               '--build-dir', case_request['build_dir'], '--games', 'Nester-4' if in_pool else 'Nester-5',
               '--backends', 'PM', '--pairs-only', '--pairs', '2:12', '2:13', '--seconds', '6', '--output', str(output)]

    def children(pid):
        found = set()
        for path in Path(f'/proc/{pid}/task').glob('*/children'):
            try:
                found.update(map(int, path.read_text().split()))
            except (FileNotFoundError, ProcessLookupError):
                pass  # The thread finished between listing and reading.
        return found

    with subprocess.Popen(command) as collector:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and collector.poll() is None:
            if output.exists() and bool(json.loads(output.read_text())['references']) == in_pool:
                active = [pid for pid in children(collector.pid) if children(pid)]
                if len(active) == (2 if in_pool else 1):
                    break
            time.sleep(0.01)
        else:
            pytest.fail('Did not observe the active native solves')

        with output.with_suffix('.json.lock').open() as lock:
            interrupted = time.monotonic()
            collector.send_signal(sig)
            fcntl.flock(lock, fcntl.LOCK_EX)
            assert time.monotonic() - interrupted < 3
            for pid in active:
                with pytest.raises(ProcessLookupError):
                    os.killpg(pid, 0)
            doc = json.loads(output.read_text())
            assert not doc['complete'] and doc['fixed_rows'] == []
            assert len(doc['references']) == int(in_pool)
        assert collector.wait(timeout=2) != 0


@pytest.fixture
def worker_checkout(tmp_path):
    for name in family.WORKER_FILES:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(family.ROOT / name, target)
    return tmp_path


def test_compact_nester_resume_checks_host_size_source(worker_checkout, case_request):
    scripts = worker_checkout / 'scripts'
    for name in ('nester_compact_fixed.py', 'gen_keiren.py', 'gen_decomp.py'):
        shutil.copyfile(ROOT / 'scripts' / name, scripts / name)
    output = worker_checkout / 'compact.json'
    fixture = ROOT / 'jupyter-examples/nester/Nestern=1_compact.gm.bz2'
    command = [sys.executable, scripts / 'nester_compact_fixed.py', fixture,
               '--n', '1', '--build-dir', case_request['build_dir'], '--pairs', '1:0', '--backends', 'AD-sym',
               '--output', output]
    subprocess.run(command, check=True)
    source = scripts / 'gen_host_order.py'
    assert json.loads(output.read_text())['tool_sha256']['scripts/gen_host_order.py'] == family.sha256(source)
    subprocess.run(command, check=True)
    with source.open('a') as stream:
        stream.write('\n')
    resume = subprocess.run(command, capture_output=True, text=True)
    assert resume.returncode != 0 and 'Recording settings differ' in resume.stderr


def test_worker_bundle_pins_imports(tmp_path, monkeypatch, worker_checkout):
    monkeypatch.setattr(family, 'ROOT', worker_checkout)
    cache = tmp_path / 'workers'
    runner, digest = family.pin_worker(cache)
    assert family.pin_worker(cache) == (runner, digest)
    source = worker_checkout / 'jupyter-examples/lexicographic_nester.py'
    before = source.read_bytes()
    source.write_bytes(before + b'\n')
    updated, new_digest = family.pin_worker(cache)
    assert new_digest != digest
    assert runner.with_name(source.name).read_bytes() == before
    assert updated.with_name(source.name).read_bytes() == before + b'\n'


def test_pinned_copy_survives_replacement_and_checks_build_stamp(tmp_path, case_request):
    import shutil
    binary = tmp_path / 'pg2adot'
    shutil.copyfile(Path(case_request['build_dir']) / binary.name, binary)
    stamp = Path(case_request['build_dir']) / 'pg2adot.provenance.json'
    shutil.copyfile(stamp, binary.with_suffix('.provenance.json'))
    pinned, provenance = family.pin_binary(binary, tmp_path / 'bin', 'pg2adot')
    shutil.copyfile(Path(case_request['build_dir']) / 'pg2pmdot', binary)
    assert family.sha256(pinned) == provenance['sha256']
    with pytest.raises(ValueError, match='Manifest SHA mismatch'):
        family.pin_binary(binary, tmp_path / 'bin', 'pg2adot')


def test_oink_failure_classification():
    assert family.failure_outcome(255, 'Lace fatal error: lace_task stack overflow! Aborting.', True) == 'oink stack'
    assert family.failure_outcome(71, '', True) == 'memory'
    assert family.failure_outcome(-6, 'terminate called after throwing an instance of std::bad_alloc', True) == 'memory'
    assert family.failure_outcome(250, 'terminated due to ABORT signal', True) == 'error'


def test_local_zielonka_without_oink_is_native_only(case_request, tmp_path, nester_workspace):
    output = tmp_path / 'native.json'
    doc = family.run('nester', case_request['build_dir'], games=['Nester-1'], backends=['zielonka'],
                     oink=tmp_path / 'absent', output=output)
    assert doc['references'] == []
    assert doc['jobs'] == 1 and doc['baseline_concurrency'] == family.BASELINE_CONCURRENCY
    row, = doc['rows']
    assert row['won'] == [22, 0] and row['native_verification'] and not row['independent_winner_check']
    assert 0 < row['local_solve_seconds'] <= row['native_cli_seconds'] + 0.001
    family.recorded('nester', output)

def test_winner_only_cli_requires_verification_and_keeps_original_ids(case_request):
    largest = 2**64 - 1
    text = f'{largest} 1 1 {largest};7 0 0 7;'
    command = [str(Path(case_request['build_dir']) / 'pg2adot'), '--algorithm=zielonka', '--format=winners']
    for flags in ([], ['--initial-shave=all']):
        result = subprocess.run([*command, *flags], input=text, capture_output=True, text=True, check=True)
        doc = json.loads(result.stdout)
        assert set(doc) == {'solve_seconds', 'complete', 'regions', 'initial_won'}
        assert doc['complete'] and doc['solve_seconds'] >= 0
        assert [set(a + b) for a, b in zip(doc['regions'], doc['initial_won'])] == [{7}, {largest}]
    assert subprocess.run([*command, '--no-verify'], input=text, capture_output=True, text=True).returncode == 2


def test_resume_min_t_with_outstanding_probes():
    directory = family.HERE / 'cabp'
    info, doc = family.recorded('cabp', directory / f'compare-{cabp.BRANCH4}-PM-old-3-7-600s.json')
    original = {r['t']: r for r in doc['fixed_rows']}
    doc.update(pairs=None, first_solve=False, min_t=True, min_t_search='threshold-7', complete=False,
               fixed_rows=[original[0], original[1]])
    family.validate_document(info, doc, directory, {}, {})
    resumed = {r['t']: r for r in doc['fixed_rows']}

    def probe(t):
        if t not in resumed:
            resumed[t] = original[t]
            doc['fixed_rows'].append(original[t])
        return resumed[t]['outcome']

    assert family.least_t(probe, info['games'][0]['t_max'], False) == dict(status='exact', lower=7, upper=7)
    assert doc['fixed_rows'] == list(original.values())
    family.validate_document(info, doc, directory, {}, {})


@pytest.mark.parametrize('name', ['nester', 'nester-mu'])
def test_pm_exclusions_require_recognized_kernel(name):
    doc = json.loads((family.HERE / name / 'fixed-tmax-3600s.json').read_bytes())
    family.check_exclusion_kernel(doc)
    doc['build_provenance']['pg2pmdot']['patch_sha256'] = '0' * 64
    with pytest.raises(ValueError, match='audited canonical-prefix'):
        family.check_exclusion_kernel(doc)


def test_pm_domination_requires_two_compatible_kernels(tmp_path):
    from family_pair_plan import pair_plan
    directory = family.HERE / 'nester'
    game = family.manifest('nester', ['Nester-3'])['games'][0]
    pair = (3, game['t_max'])
    explicit = {(game['id'], 'PM+iter'): [pair]}
    key = game['id'], 'PM+iter', *pair
    good = dict(source_commit=family.CABP_HEAD, patch_sha256=family.HOST_DIAGNOSTICS)
    old = dict(good, source_commit=family.CABP_PARENT)
    assert pair_plan(directory, [game], explicit, 2, pm_stamp=good)[key]['outcome'] == family.DOMINATED
    for target in (old, {}):
        assert 'outcome' not in pair_plan(directory, [game], explicit, 2, pm_stamp=target)[key]

    # A fixture-matched solve with an old or unknown stamp cannot stand in for the corrected build.
    recording = json.loads((directory / 'table-orders-canonical-60s.json').read_bytes())
    for stamp in (old, {}):
        recording['build_provenance'] = {'pg2pmdot': stamp}
        (tmp_path / 'results-60s.json').write_text(json.dumps(recording))
        assert 'outcome' not in pair_plan(tmp_path, [game], explicit, 2, pm_stamp=good)[key]
