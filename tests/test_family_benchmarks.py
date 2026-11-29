"""Check bounded family reporting, fixture identity, and honest map coverage."""

import bz2
from copy import deepcopy
import gzip
import runpy
import shutil
import signal
import subprocess
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'jupyter-examples'))
import family_benchmarks as family
import fixed_pair_maps as fixed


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
    family.validate_fixed_row(row, game)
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
    with pytest.raises(AssertionError):
        family.validate_fixed_row(row, game)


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
    monkeypatch.setattr(family, 'manifest', lambda _: dict(games=[game]))

    def measured(request, seconds):
        result = dict(outcome='timeout', seconds=seconds, timeout_seconds=seconds, memory_gib=2)
        if request['backend'] == 'reference' and seconds == 60:
            family.save_winners(request['save_reference'], [bytes([31]), bytes([0])], game)
            result['outcome'] = 'solved'
        return result

    monkeypatch.setattr(family, 'measure', measured)
    first = family.run('cabp', case_request['build_dir'], seconds=60)
    saved = directory / first['references'][0]['bitset_file']
    original = saved.read_bytes()
    second = family.run('cabp', case_request['build_dir'], seconds=1, output=directory / 'short.json')
    assert second['references'][0]['outcome'] == 'timeout'
    assert saved.read_bytes() == original
    assert not list(saved.parent.glob('.winners-*'))
    with pytest.raises(AssertionError, match='jobs'):
        family.run('cabp', case_request['build_dir'], seconds=60, jobs=1)
    import ijson
    with monkeypatch.context() as context:
        context.setattr(ijson, '__version__', 'different-parser')
        with pytest.raises(AssertionError, match='ijson_version'):
            family.run('cabp', case_request['build_dir'], seconds=60)
    saved.write_bytes(b'corrupt reference')
    with pytest.raises(ValueError, match='checksum'):
        family.run('cabp', case_request['build_dir'], seconds=60)
    saved.write_bytes(original)
    saved.unlink()
    with pytest.raises(FileNotFoundError):
        family.run('cabp', case_request['build_dir'], seconds=60)


@pytest.fixture
def cap_rows(case_request, tmp_path):
    ref = tmp_path / 'winners.gz'
    family.measure(dict(case_request, backend='reference', save_reference=str(ref)), 10)

    rows = []
    for mode, cache in [('off', 'off'), ('all', 'off'), ('all', 'adaptive')]:
        result = family.measure(dict(case_request, backend='PM', pair=[2, 2], cap_overflow=mode,
                                     cap_cache=cache, probe_interval=1, reference=str(ref)), 10)
        assert result['outcome'] == 'solved'
        assert result['worker_limits_bytes'] == family.worker_limits(2)
        passes = result['pm_round_work']
        assert [p['player'] for p in passes] == [0, 1]
        for key, count in result['pm_work'].items():
            assert count == sum(p[key] for p in passes)
        rows.append(dict(result, mode=mode, cache=cache, schedule='round-robin', family='test', game='tiny',
                         backend='PM', order='fixed', repeat=0, machine='host',
                         binary_sha256='binary'))
    return rows


def cap_document(rows, schedules=('round-robin',)):
    return dict(rows=rows, metadata=dict(schedules=list(schedules), schedule_parameters=family.CAP_TUNING,
                                         probe_interval=1))


def test_cap_collector_and_cache_pairs(cap_rows):
    from cap_overflow_bench import paired_rows

    rows = cap_rows
    assert paired_rows(cap_document(rows))[-1]['alloc_failures'] == 0

    for field, value, message in [('final_pair', [3, 2], 'Host sequence'),
                                  ('rounds_sha256', 'different labels', 'labels'),
                                  ('outcome', 'unsolved', 'Completion'),
                                  ('unresolved', 2, 'certified partition'),
                                  ('machine', 'other host', 'execution hosts'),
                                  ('binary_sha256', 'other binary', 'binaries')]:
        damaged = deepcopy(rows)
        damaged[1][field] = value
        with pytest.raises(ValueError, match=message):
            paired_rows(cap_document(damaged))

    damaged = deepcopy(rows)
    damaged[1]['pm_round_work'][0]['active'] += 1
    with pytest.raises(ValueError, match='Host sequence'):
        paired_rows(cap_document(damaged))


@pytest.mark.parametrize(('schedule', 'outcome'), [('hot', 'solved'), ('round-robin', 'timeout')])
def test_duplicate_cap_comparator(cap_rows, schedule, outcome):
    from cap_overflow_bench import paired_rows, resume_rows

    plain = cap_rows[1]
    plain.update(mode='prefix', schedule=schedule)
    duplicate = dict(plain, outcome=outcome, seconds=60 if outcome == 'timeout' else 10 * plain['seconds'])
    rows = [*cap_rows, duplicate]
    arms = {(r['mode'], r['cache'], r['schedule']) for r in rows}
    with pytest.raises(ValueError, match='duplicate arm'):
        paired_rows(cap_document(rows, family.SCHEDULES))
    with pytest.raises(ValueError, match='duplicate arm'):
        resume_rows(rows, arms, plain['machine'])


def test_compact_verified_comparisons(cap_rows):
    import hashlib
    from cap_overflow_evidence import compact, read_rows

    off, plain, cached = cap_rows
    hot = deepcopy(plain)
    hot.update(schedule='hot', seconds=2)
    for p in hot['pm_round_work']:
        p['schedule'] = 'hot'
    plain['seconds'] = 4
    off = {k: v for k, v in off.items() if k not in ('pm_work', 'pm_round_work', 'native_verification')}
    off.update(outcome='timeout', seconds=60)
    doc = cap_document([off, plain, cached, hot], family.SCHEDULES)
    manifest = dict(binary_sha256='binary', revision='rev', compiler=dict(full_version='clang'),
                    buildtype='release', source_sha256={}, b_ndebug='true')
    doc['created_utc'] = 'test'
    doc['metadata'].update(build_manifest=manifest, memory_gib=2, timeout_seconds=10)
    data = compact(json.dumps(doc).encode())
    assert data['provenance']['build_manifest_sha256'] == hashlib.sha256(
        (json.dumps(manifest, indent=2) + '\n').encode()).hexdigest()
    baseline, rr, cache, hot_row = read_rows(data)
    assert baseline['probes'] is None and baseline['native_verification'] is None
    assert hot_row['speedup'] is None and hot_row['hot_speedup'] == 2
    assert rr['host_sequence_id'] == hot_row['host_sequence_id'] == 0
    assert sum(n for _, n, _ in rr['cutoffs']) == rr['probes']
    assert cache['cache_speedup'] == 4 / cached['seconds']
    plain['native_verification'] = False
    assert read_rows(compact(json.dumps(doc).encode()))[-1]['hot_speedup'] is None
    data['rows'].append(data['rows'][1])
    with pytest.raises(ValueError, match='duplicate arm'):
        read_rows(data)


def test_cache_ratio_after_cap_off_failure(cap_rows):
    from cap_overflow_bench import paired_rows

    off, plain, cached = cap_rows
    plain['seconds'], cached['seconds'] = 4.0, 2.0
    for status in ('timeout', 'memory', 'output limit', 'error'):
        off['outcome'] = status
        pair = paired_rows(cap_document(cap_rows))[-1]
        assert pair['baseline_status'] == status and pair['speedup'] is None
        assert pair['cache_speedup'] == 2
    for run in (plain, cached):
        for field in ('native_verification', 'independent_winner_check'):
            run[field] = False
            assert paired_rows(cap_document(cap_rows))[-1]['cache_speedup'] is None
            run[field] = True
        for field in ('budget_refused', 'alloc_failures'):
            run['pm_work'][field] = 1
            assert paired_rows(cap_document(cap_rows))[-1]['cache_speedup'] is None
            run['pm_work'][field] = 0


def test_cap_schedule_waiver_is_per_pass(cap_rows):
    from cap_overflow_bench import paired_rows

    cached = cap_rows[-1]
    first, second = cached['pm_round_work']
    first['attempts'] += 1
    cached['pm_work']['alloc_failures'] = second['alloc_failures'] = second['base_scratch_failed'] = 1
    with pytest.raises(ValueError, match='per-pass'):
        paired_rows(cap_document(cap_rows))
    # Optional failures on the differing pass must preserve its work too.
    second['alloc_failures'] = second['base_scratch_failed'] = 0
    first['alloc_failures'] = 1
    with pytest.raises(ValueError, match='per-pass'):
        paired_rows(cap_document(cap_rows))
    first['base_scratch_failed'] = cached['pm_work']['base_scratch_failed'] = 1
    pair = paired_rows(cap_document(cap_rows))[-1]
    assert pair['cache_schedule_matches'] is False and pair['base_scratch_failed'] == 1
    assert pair['cache_speedup'] is None and pair['speedup'] is None


def test_cap_backend_sequence(cap_rows):
    from cap_overflow_bench import paired_rows

    for row in cap_rows:
        seq = [p['backend'] for p in row['pm_round_work']]
        assert row['dispatch'] == {key: seq.count(key) for key in ('simd', 'scalar')}
    # Opposite dispatch order with identical totals, even when cap-off timed out.
    cap_rows[0]['outcome'] = 'timeout'
    for run, backends in zip(cap_rows[1:], [('simd', 'scalar'), ('scalar', 'simd')]):
        run['dispatch'] = dict(simd=1, scalar=1)
        for record, backend in zip(run['pm_round_work'], backends, strict=True):
            record['backend'] = backend
    with pytest.raises(ValueError, match='backend sequence'):
        paired_rows(cap_document(cap_rows))


def test_cap_collector_requires_telemetry():
    with pytest.raises(ValueError, match='dispatched'):
        family.cap_work('', 1)
    with pytest.raises(ValueError, match='invalid'):
        family.cap_work('PM cap player=0 k=2', 1)
    with pytest.raises(ValueError, match='player passes'):
        family.cap_work('even: k=2 t=2 depth=2 vertices=0 lifts=0', 0)


def test_cap_cutoff_schema(cap_rows):
    from cap_overflow_bench import paired_rows

    def line(p):
        counts = 'unavailable'
        if p['cutoffs'] is not None:
            counts = ','.join(':'.join(map(str, item)) for item in p['cutoffs']) or '-'
        return 'PM cap ' + ' '.join(f'{k}={v}' for k, v in dict(p, cutoffs=counts).items())

    records = cap_rows[1]['pm_round_work']
    detail = '\n'.join(map(line, records))
    assert family.cap_work(detail, 2)[0] == records
    assert family.cap_work(detail.replace('cutoffs_failed=0 ', ''), 2)[0] == records
    for damaged in (detail.replace('cooldown=', 'unknown='), detail.replace('cooldown=2 ', ''),
                    detail.replace('cooldown=2', 'cooldown=2 cooldown=2'),
                    detail.replace('cutoffs=', 'cutoffs=-1:0:1,'),
                    detail.replace('cutoffs_failed=0', 'cutoffs_failed=1')):
        with pytest.raises(ValueError):
            family.cap_work(damaged, 2)

    records[0].update(cutoffs=None, cutoffs_failed=1)
    detail = '\n'.join(map(line, records))
    with pytest.raises(ValueError, match='per-cutoff'):
        family.cap_work(detail.replace('cutoffs_failed=1', 'cutoffs_failed=0'), 2)
    cap_rows[1]['pm_round_work'], cap_rows[1]['pm_work'] = family.cap_work(detail, 2)
    assert cap_rows[1]['pm_work']['alloc_failures'] == 0
    plain, cached = paired_rows(cap_document(cap_rows))
    assert plain['cutoffs_failed'] == 1 and plain['probe_status'] == 'solved'
    assert cached['cache_schedule_matches'] is None and cached['cache_speedup'] is None
    cap_rows[2]['pm_round_work'][0]['attempts'] += 1
    with pytest.raises(ValueError, match='per-pass'):
        paired_rows(cap_document(cap_rows))


def test_cap_cross_schedule_pairing(cap_rows):
    from cap_overflow_bench import paired_rows

    # A timed-out baseline still leaves two comparable completed schedules.
    cap_rows[0]['outcome'] = 'timeout'
    hot = deepcopy(cap_rows[2])
    hot['schedule'] = 'hot'
    for p in hot['pm_round_work']:
        p['schedule'] = 'hot'
        p['lifts'] += 1
    rows = [*cap_rows, hot]
    doc = cap_document(rows, family.SCHEDULES)
    assert paired_rows(doc)[-1]['cache_speedup'] is None
    for key, value in [('rounds_sha256', 'changed'), ('final_pair', [9, 9]),
                       ('partition_sha256', 'changed')]:
        with pytest.raises(ValueError):
            paired_rows(dict(doc, rows=[*cap_rows, dict(hot, **{key: value})]))
    hot['pm_round_work'][0]['sample_stride'] += 1
    with pytest.raises(ValueError, match='tuning'):
        paired_rows(doc)


def test_cap_schedule_provenance(cap_rows):
    from cap_overflow_bench import paired_rows

    off, plain, cached = cap_rows
    for row in (plain, cached):
        row['schedule'] = 'hot'
        for p in row['pm_round_work']:
            p['schedule'] = 'hot'
    assert len(paired_rows(cap_document(cap_rows, ['hot']))) == 2
    with pytest.raises(ValueError, match='schedules in provenance'):
        paired_rows({'rows': cap_rows})
    for status in ('solved', 'timeout'):
        plain['outcome'] = status
        with pytest.raises(ValueError, match='schedule.*provenance'):
            paired_rows(cap_document([off, plain], ['round-robin']))
    off['schedule'] = 'hot'
    with pytest.raises(ValueError, match='schedule.*provenance'):
        paired_rows(cap_document(cap_rows, ['hot']))


def test_cap_partial_pairs_require_identical_ids(tmp_path):
    from cap_overflow_bench import paired_rows

    path = tmp_path / 'report.json'
    rows = []
    for mode, cache, won, left in [('off', 'off', [0, 1], [2, 3]), ('prefix', 'off', [0, 1], [2, 3]),
                                   ('prefix', 'adaptive', [0, 2], [1, 3])]:
        trees = [dict(parameters=dict(k=2, t=1), tree=dict(vertices=side), shaved=[], attracted=[])
                 for side in (won, [])]
        path.write_text(json.dumps(dict(rounds=[dict(trees=trees, unresolved=left, complete=False)])))
        result = family.reduce_report(path, 'PM', dict(vertices=4), cap_record=True)
        rows.append(dict(result, mode=mode, cache=cache, schedule='round-robin', family='test', game='partial', backend='PM',
                         order='fixed', repeat=0, seconds=1, machine='host', binary_sha256='binary',
                         worker_limits_bytes=family.worker_limits(2), pm_round_work=[], dispatch={}))
    assert all(r['won'] == [2, 0] and r['unresolved'] == 2 for r in rows)
    assert rows[0]['partition_sha256'][2] != rows[2]['partition_sha256'][2]
    with pytest.raises(ValueError, match='certified partition'):
        paired_rows(cap_document(rows))


def test_cap_interval_bound(case_request, tmp_path):
    from ctypes import c_size_t
    from cap_overflow_bench import check_intervals

    maximum = c_size_t(-1).value // 8
    output = tmp_path / 'out.json'
    run = subprocess.run([sys.executable, str(family.HERE / 'cap_overflow_bench.py'),
                          '--probe-interval', str(maximum + 1), '--output', str(output)],
                         capture_output=True, text=True)
    assert run.returncode and 'SIZE_MAX/8' in run.stderr and not output.exists()
    req = dict(case_request, backend='PM', pair=[2, 2], cap_overflow='root', probe_interval=maximum)
    records = family.measure(req, 10)['pm_round_work']
    check_intervals(records, 'root', maximum)
    assert all(p['base_interval'] == maximum and p['probes'] == 0 for p in records)
    with pytest.raises(ValueError, match='Native base interval'):
        check_intervals(records, 'root', 1)


def test_fixture_digest_under_optimized_python(tmp_path):
    directory = tmp_path / 'cabp'
    directory.mkdir()
    (directory / 'game.pg').write_text('0 0 0 0,0;')
    (directory / 'manifest.json').write_text(json.dumps(dict(games=[dict(file='game.pg', sha256='wrong')])))
    run = subprocess.run([sys.executable, '-O', '-c',
                          "import family_benchmarks as f; from pathlib import Path; import sys; "
                          "f.HERE = Path(sys.argv[1]); f.manifest('cabp')", str(tmp_path)],
                         cwd=family.HERE, capture_output=True, text=True)
    assert run.returncode and 'ValueError: Fixture SHA-256 mismatch' in run.stderr


@pytest.fixture
def release_manifest():
    return dict(revision='a' * 40, buildtype='release', b_ndebug='true', compiler={'version': '21'},
                source_sha256={k: 'b' * 64 for k in ('src/pm_cap.h', 'src/pm_lift.c')},
                compile_commands=[{'command': 'cc -O3 -c pm_lift.c'}], link_command='cc -o pg2pmdot',
                optimized=True, instrumentation=[], snapshot_verifier=False, unclassified_args={})


def test_cap_build_identity(tmp_path, release_manifest):
    from cap_overflow_bench import build_identity

    binary = tmp_path / 'pg2pmdot'
    binary.write_bytes(b'first executable')
    manifest = dict(release_manifest, binary_sha256=family.sha256(binary))
    path = tmp_path / 'pm-cap-build.json'
    path.write_text(json.dumps(manifest))
    assert build_identity(tmp_path, False) == manifest
    path.write_text(json.dumps({k: v for k, v in manifest.items() if k != 'unclassified_args'}))
    with pytest.raises(ValueError, match='rebuild pm-cap-manifest'):
        build_identity(tmp_path, False)
    for change in [dict(buildtype='debug'), dict(snapshot_verifier=True), dict(unclassified_args={'cli': ['@rsp']})]:
        path.write_text(json.dumps(dict(manifest, **change)))
        with pytest.raises(ValueError, match='allow-debug'):
            build_identity(tmp_path, False)
        assert build_identity(tmp_path, True) == dict(manifest, **change)
    binary.write_bytes(b'replacement executable')
    with pytest.raises(ValueError, match='digest'):
        build_identity(tmp_path, True)


def test_cap_resume_restarts_foreign_incomplete_repeats():
    from cap_overflow_bench import resume_rows

    arms = [('off', 'off', 'round-robin'), ('prefix', 'off', 'hot')]
    rows = [dict(game='toy', family='test', order='fixed', backend='PM', repeat=0, machine='A',
                 mode=m, cache=c, schedule=s) for m, c, s in arms]
    interrupted = [*rows, dict(rows[0], repeat=1)]
    assert resume_rows(interrupted, arms, 'B') == rows
    assert resume_rows(interrupted, arms, 'A') == interrupted
    with pytest.raises(ValueError, match='mixes execution hosts'):
        resume_rows([rows[0], dict(rows[1], machine='B')], arms, 'A')


def test_worker_memory_limit_is_linux_only(monkeypatch):
    for system in ('darwin', 'linux'):
        monkeypatch.setattr(sys, 'platform', system)
        limits = family.worker_limits(3)
        assert limits['RLIMIT_FSIZE'] == 2 * 1024**3 and limits['RLIMIT_CORE'] == 0
        assert limits.get('RLIMIT_AS') == (3 * 1024**3 if system == 'linux' else None)


def test_cap_stages_binary_before_baseline(case_request, tmp_path, monkeypatch, release_manifest):
    import cap_overflow_bench as runner

    build = tmp_path / 'build'
    build.mkdir()
    binary = build / 'pg2pmdot'
    shutil.copy2(Path(case_request['build_dir']) / binary.name, binary)
    digest = family.sha256(binary)
    (build / 'pm-cap-build.json').write_text(json.dumps(dict(release_manifest, binary_sha256=digest)))
    measured = family.measure
    executed = []

    def swap(request, seconds):
        cli = Path(request['build_dir']) / binary.name
        executed.append((cli, family.sha256(cli)))
        result = measured(request, seconds)
        if len(executed) == 1:
            replacement = build / 'replacement'
            replacement.write_text('#!/bin/sh\nexit 9\n')
            replacement.chmod(0o755)
            replacement.replace(binary)
        return result

    monkeypatch.setattr(family, 'measure', swap)
    args = SimpleNamespace(build_dir=build, output=tmp_path / 'results.json', families=['nester'],
                           games=['Nester-1'], seconds=10, memory_gib=2, probe_interval=1,
                           modes=['off', 'root'], caches=['off'], schedules=['round-robin'], allow_debug=True, pm_backend='simd',
                           backends=['PM'], orders=['table'], pair=[3, 4], repeats=1)
    doc = runner.run(args)
    assert [r['outcome'] for r in doc['rows']] == ['solved', 'solved']
    assert doc['metadata']['allow_debug'] is True
    assert executed[0] == executed[1] and executed[0][1] == digest
    assert executed[0][0] != binary and not executed[0][0].exists()
    with pytest.raises(ValueError, match='digest'):
        runner.run(args)


@pytest.mark.parametrize('swap', ['fixture', 'reference'])
def test_cap_worker_rejects_replaced_inputs(case_request, tmp_path, swap):
    ref = tmp_path / 'winners.gz'
    family.measure(dict(case_request, backend='reference', save_reference=str(ref)), 10)
    req = dict(case_request, backend='PM', pair=[2, 2], cap_overflow='off', reference=str(ref),
               reference_sha256=family.sha256(ref), fixture_sha256=case_request['game']['sha256'])
    if swap == 'reference':
        ref.write_bytes(gzip.compress(gzip.decompress(ref.read_bytes()), mtime=1))
    else:
        path = Path(req['path'])
        path.write_bytes(bz2.compress(bz2.decompress(path.read_bytes()) + b'\n'))
    row = family.measure(req, 10)
    assert row['outcome'] == 'error' and 'SHA-256 mismatch' in row['detail']
    assert 'pm_work' not in row


@pytest.mark.parametrize(('command', 'outcome', 'code'), [
    ("echo 'file too large' >&2; kill -SEGV $$", 'error', -signal.SIGSEGV),
    ('kill -XFSZ $$', 'output limit', -signal.SIGXFSZ),
    ("echo 'file too large' >&2; exit 1", 'output limit', 1),
])
def test_cap_worker_signal_before_diagnostic(case_request, tmp_path, command, outcome, code):
    binary = tmp_path / 'pg2pmdot'
    binary.write_text('#!/bin/sh\n' + command + '\n')
    binary.chmod(0o755)
    row = family.measure(dict(case_request, build_dir=str(tmp_path), backend='PM', cap_overflow='off'), 10)
    assert (row['outcome'], row['returncode']) == (outcome, code)


def test_cap_manifest_apple_linker_defaults():
    ordinary_flag = runpy.run_path(str(ROOT / 'ci/pm-cap-manifest.py'))['ordinary_flag']
    for flag in ('-Wl,-dead_strip_dylibs', '-Wl,-headerpad_max_install_names'):
        assert ordinary_flag(flag)
        assert not ordinary_flag(flag + ',@extra.rsp')


@pytest.mark.parametrize(('cache', 'override'), [('ccache', ''), ('/opt/bin/sccache', ''), ('ccache', '-O0')])
def test_cap_manifest_compiler_cache(tmp_path, monkeypatch, cache, override):
    from cap_overflow_bench import build_identity

    binary = tmp_path / 'pg2pmdot'
    binary.touch()
    (tmp_path / 'pm_lift.c').touch()
    info = tmp_path / 'meson-info'
    info.mkdir()
    options = dict(buildtype='release', b_ndebug='true', b_lto=False, b_sanitize='none', b_coverage=False, b_pgo='off')
    (info / 'intro-buildoptions.json').write_text(json.dumps([dict(name=k, value=v) for k, v in options.items()]))
    compiler = dict(exelist=[cache, 'cc', '-DNDEBUG'], linker_exelist=['clang'], version='test')
    (info / 'intro-compilers.json').write_text(json.dumps({'host': {'c': compiler}}))
    obj = 'libpm_lift.a.p/src_pm_lift.c.o'
    compile_cmd = (f'{cache} cc -DNDEBUG -I. -D_FILE_OFFSET_BITS=64 -Wall -Wextra -Wpedantic -O3 {override} '
                   f'-fvisibility=hidden -fPIC -MD -MQ {obj} -MF {obj}.d -o {obj} -c pm_lift.c')
    link_cmd = f'clang -o pg2pmdot {obj} -Wl,--as-needed -Wl,--no-undefined -Wl,-O1'
    database = [dict(directory=str(tmp_path), output=obj, command=compile_cmd, file='pm_lift.c'),
                dict(directory=str(tmp_path), output=binary.name, command=link_cmd)]
    check_output = subprocess.check_output

    def replay(command, **kwargs):
        if command[-2:] == ['-t', 'compdb']:
            return json.dumps(database)
        if command[-3:] == ['inputs', '-E', binary.name]:
            return obj
        return check_output(command, **kwargs)

    monkeypatch.setattr(subprocess, 'check_output', replay)
    main = runpy.run_path(str(ROOT / 'ci/pm-cap-manifest.py'))['main']
    main(tmp_path / 'pm-cap-build.json', binary, ROOT)
    manifest = build_identity(tmp_path, allow_debug=bool(override))
    assert manifest['compiler_cache'] == cache
    assert manifest['unclassified_args'] == {} and manifest['snapshot_verifier'] is False
    assert manifest['optimization'][obj] == (override or '-O3')
    if override:
        with pytest.raises(ValueError, match='allow-debug'):
            build_identity(tmp_path, False)


@pytest.mark.parametrize('diagnostic', ['O0', 'ubsan', 'CFLAGS', 'LDFLAGS', 'unknown', 'release'])
def test_cap_effective_release_flags(tmp_path, diagnostic):
    from cap_overflow_bench import build_identity

    build = tmp_path / 'build'
    meson = shutil.which('meson')
    setup = [meson, 'setup', str(build), str(ROOT), '--buildtype=release', '-Db_ndebug=true',
             '-Dlenstree=disabled']
    env = dict(os.environ, CFLAGS='', LDFLAGS='' if diagnostic == 'release' else '-fno-lto')
    if diagnostic == 'O0':
        env['CFLAGS'] = '-O0'
        env.update(CC=shutil.which('cc'), NINJA=shutil.which(os.environ.get('NINJA', 'ninja')))
    elif diagnostic == 'ubsan':
        setup.append('-Db_sanitize=undefined')
    elif diagnostic == 'unknown':
        env['CFLAGS'] = '-fno-inline'
    elif diagnostic in ('CFLAGS', 'LDFLAGS'):
        rsp = tmp_path / 'build-args.rsp'
        rsp.write_bytes(b'-O0\r\n')
        token = '@' + str(rsp)
        env[diagnostic] += ' ' + token
    subprocess.run(setup, env=env, check=True)
    compile_cmd = [meson, 'compile', '-C', str(build), '-j1']
    if diagnostic == 'O0':
        subprocess.run([*compile_cmd, 'pg2pmdot'], env=env, check=True)
        # Keep the version generator's tools on PATH and require Meson and the sidecar to use NINJA.
        for tool in ('git', 'dirname'):
            (tmp_path / tool).symlink_to(shutil.which(tool))
        env['PATH'] = str(tmp_path)
    subprocess.run([*compile_cmd, 'pm-cap-manifest'], env=env, check=True)
    if diagnostic == 'release':
        assert build_identity(build, False)['unclassified_args'] == {}
        return
    with pytest.raises(ValueError, match='allow-debug'):
        build_identity(build, False)
    manifest = build_identity(build, True)
    assert manifest['b_ndebug'] == 'true'
    assert manifest['snapshot_verifier'] is (None if diagnostic in ('CFLAGS', 'unknown') else False)
    assert '-fno-lto' in manifest['link_command']
    assert manifest['lto_flags']['pg2pmdot'] == '-fno-lto'
    kernel, = [c for c in manifest['compile_commands'] if Path(c['file']).name == 'pm_lift.c']
    if diagnostic == 'O0':
        assert kernel['command'].index('-O3') < kernel['command'].index('-O0')
        assert manifest['optimization'][kernel['output']] == '-O0' and not manifest['optimized']
    elif diagnostic == 'ubsan':
        assert 'undefined' in manifest['b_sanitize'] and manifest['optimized']
        assert '-fsanitize=undefined' in manifest['instrumentation']
        assert '-fsanitize=undefined' in manifest['link_command']
    elif diagnostic == 'unknown':
        assert '-fno-inline' in manifest['unclassified_args'][kernel['output']]
    else:
        output = kernel['output'] if diagnostic == 'CFLAGS' else 'pg2pmdot'
        assert token in manifest['unclassified_args'][output]
        assert manifest['optimization'][output] is None and not manifest['optimized']
        assert manifest['response_files'][token] == dict(content='-O0\r\n', sha256=family.sha256(rsp))
