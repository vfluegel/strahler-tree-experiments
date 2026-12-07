"""Check bounded family reporting, fixture identity, and honest map coverage."""

import bz2
import fcntl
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
        stamped = tmp_path / 'tools'
        stamped.mkdir()
        for name in ('pg2adot', 'pg2pmdot'):
            (stamped / name).symlink_to(build / name)
            stamp = dict(sha256=family.sha256(build / name), source_commit='a' * 40, patch_sha256='b' * 64)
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
    monkeypatch.setattr(family, 'manifest', lambda _: dict(games=[game]))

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


def test_nester_exclusion_plan_accounts_for_every_case():
    from family_pair_plan import host_size, pair_plan
    # Native pg2adot --stats on Nester-3 at (3,3).
    assert [host_size(3, 3, h) for h in (8, 7)] == [9360, 5801]
    games = family.manifest('nester')['games'][2:6]
    explicit = {(g['id'], b): [(k, g['t_max']) for k in (2, 3)] for b in family.FIXED_BACKENDS for g in games}
    plan = pair_plan(family.HERE / 'nester', games, explicit, 2)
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
