"""Heat-map preparation, checkpoint replay and winner adjudication."""
import bz2
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import kt_heatmap as kt
import kt_maps as maps

BUILD = Path(os.environ.get('STRAHLER_BUILD_DIR', ROOT / 'build')).resolve()
native = pytest.mark.skipif(any(not (BUILD / b).is_file() for b in ('pg2adot', 'pg2pmdot')),
                            reason='build the native solvers')
HEADER = dict(schema=2, set='keiren', jobs=1)
GAME = 'games/example.gm'


def live_commands(backends=kt.BACKENDS):
    return kt.commands(backends, explicit_plain=('pg2adot', 'pg2pmdot'))


def published_commands():
    with (kt.DATA / 'keiren-sym-skip-chain-scc-deep.jsonl').open() as stream:
        return json.loads(stream.readline())['commands']


def test_published_backend_commands():
    for path in kt.DATA.glob('*.jsonl'):
        with path.open() as stream:
            header = json.loads(stream.readline())
        recorded = header['commands']
        # The depth supplements and Zielonka journals pin explicit plain passes.
        explicit = {name for name, stamp in header['binaries'].items()
                    if stamp['source_commit'].startswith(('cc5058e', 'f377aa8'))}
        assert kt.commands(recorded, explicit_plain=explicit) == recorded, path.name


@pytest.mark.parametrize('path', sorted(kt.DATA.glob('*.jsonl')), ids=lambda path: path.stem)
def test_published_default_validation(path, monkeypatch, capsys):
    # Default --validate reports games attempted and backend outcomes, or just pairs for supplements.
    expected = {
        'keiren-extra': ((1037, 1037), (4148, 8296)),
        'keiren-skip-chain-tab-p2': ((1037, 1037), (2074, 6222)),
        'keiren-skip-chain-tab': ((1037, 1037), (2074, 6222)),
        'keiren-sym-skip-chain-scc-deep': ((230, 230),),
        'keiren-sym-skip-chain-scc': ((1037, 1037), (2074, 6222)),
        'keiren-zielonka': ((1037, 1037), (2074, 2074)),
        'keiren': ((1037, 1037), (4148, 4148)),
        'smoke-keiren': ((5, 1037), (20, 4148)),
        'smoke-syntcomp': ((6, 484), (24, 1936)),
        'syntcomp-extra': ((484, 484), (1936, 3872)),
        'syntcomp-skip-chain-tab-p2': ((484, 484), (968, 2904)),
        'syntcomp-skip-chain-tab': ((484, 484), (968, 2904)),
        'syntcomp-sym-skip-chain-scc-deep': ((116, 116),),
        'syntcomp-sym-skip-chain-scc': ((484, 484), (968, 2904)),
        'syntcomp-zielonka': ((484, 484), (968, 968)),
        'syntcomp': ((484, 484), (1936, 1936)),
    }[path.stem]
    with path.open() as stream:
        dataset = json.loads(stream.readline())['set']
    monkeypatch.setattr(sys, 'argv', ['kt_heatmap.py', '--set', dataset, '--validate', '--output', str(path)])
    with pytest.raises(SystemExit) as result:
        kt.main()
    status = capsys.readouterr().out.splitlines()[0]
    assert re.findall(r'[\d,]+ of [\d,]+', status) == [f'{n:,} of {total:,}' for n, total in expected]
    assert result.value.code == int(any(n != total for n, total in expected))


def args(*backends):
    return SimpleNamespace(seconds=5, jobs=1, scratch_bytes=16 << 20, set='keiren',
                           backends=backends, retry_failed=False, only_skipped_in=None)


def test_sample_survives_resume_and_catalog_reordering():
    paths = ['archive/one.gm', 'archive/two.gm', 'archive/three.gm', 'other.gm']
    pattern = re.compile('^archive/')
    selected = kt.select_games(paths, pattern, 2)
    ranked = sorted(paths[:3], key=lambda p: sha256(p.encode()).digest())
    assert selected == set(ranked[:2])
    recorded = {ranked[1]}
    resumed = kt.select_games(reversed(paths), pattern, 2)
    assert resumed == selected and resumed - recorded == {ranked[0]}
    assert kt.select_games(paths, pattern, None) == set(paths[:3])


def test_incomplete_coverage_and_outcome_groups(tmp_path):
    header = HEADER | {'expected_games': 1}
    checkpoint = dict(type='game', attempt=1, game=GAME, preparation='conversion timeout', pg_sha256=None)
    path = tmp_path / 'progress.jsonl'
    with path.open('wb') as stream:
        for row in (header, checkpoint):
            kt.append(stream, row)
    replay, runs = maps.read_recording(path, 'keiren')
    assert replay['attempted_games'] == 1
    complete, message = maps.campaign_status('keiren', {GAME}, replay['attempted_games'], runs)
    assert not complete and 'Incomplete campaign' in message and '0 of 4' in message
    row = dict(game=GAME, attempt=1, pg_sha256=None, outcome='conversion timeout', final_pair=None)
    with path.open('ab') as stream:
        for b in kt.BACKENDS[:-1]:
            kt.append(stream, row | {'backend': b})
    _, runs = maps.read_recording(path, 'keiren')
    assert not maps.campaign_status('keiren', {GAME}, 1, runs)[0]
    with path.open('ab') as stream:
        kt.append(stream, row | {'backend': kt.BACKENDS[-1]})
    _, runs = maps.read_recording(path, 'keiren')
    assert maps.campaign_status('keiren', {GAME}, 1, runs)[0]
    catalog = maps.release_games('keiren')
    with pytest.raises(ValueError, match='expected_games'):
        maps.read_recording(path, 'keiren', catalog=catalog)
    assert not maps.campaign_status('keiren', {'other.gm'}, 1, runs)[0]
    with pytest.raises(ValueError, match='unknown keiren release member'):
        maps.read_recording(path, 'keiren', catalog={'other.gm'})
    statuses = ['complete', 'partial', 'timeout', 'out of memory', 'crash', 'unsupported acceptance',
                'conversion out of memory', 'conversion timeout', 'input memory limit', 'priority depth limit']
    rows = {o: dict(outcome=o, seconds=1 if i < 5 else None) for i, o in enumerate(statuses)}
    assert maps.outcomes(rows, 11) == {
        'Recorded': 10, 'Solver runs': 5, 'Solved': 1, 'Partial': 1, 'Timeout': 1, 'Failed': 7,
        'Conversion': 3, 'Memory': 2, 'Crash': 1, 'Other failures': 1, 'Missing': 1}


def test_validate_covers_only_selected_backends(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'progress.jsonl'
    name = 'lifting-skip-chain-tab+iter'
    header = HEADER | dict(commands=kt.commands([name]), expected_games=1)
    common = dict(game=GAME, attempt=1, pg_sha256=None)
    with path.open('wb') as stream:
        kt.append(stream, header)
        kt.append(stream, dict(common, type='game', preparation='conversion timeout'))
    monkeypatch.setattr(maps, 'release_games', lambda _: {GAME})
    argv = ['kt_heatmap.py', '--set', 'keiren', '--output', str(path), '--validate']
    monkeypatch.setattr(sys, 'argv', argv)
    with pytest.raises(SystemExit) as result:
        kt.main()
    assert result.value.code == 1 and 'No backend outcomes' in capsys.readouterr().out
    with path.open('ab') as stream:
        kt.append(stream, dict(common, backend=name, outcome='conversion timeout', final_pair=None))
    for flags, expected, code in [([], 1, 0), (['--backends', name], 1, 0),
                                  (['--backends', 'lifting', name], 2, 1)]:
        monkeypatch.setattr(sys, 'argv', argv + flags)
        with pytest.raises(SystemExit) as result:
            kt.main()
        assert result.value.code == code
        assert f'1 of {expected} backend outcomes' in capsys.readouterr().out


@pytest.mark.parametrize('retried', [False, True])
def test_validate_without_backends_counts_every_recorded_backend(tmp_path, monkeypatch, capsys, retried):
    path = tmp_path / 'progress.jsonl'
    name = 'pm-strahler-skip-chain+iter'
    games = [GAME, 'other.gm']
    header = HEADER | dict(commands=kt.commands([*kt.BACKENDS, name]), expected_games=2)

    def attempt(stream, game, number, backends):
        common = dict(game=game, attempt=number, pg_sha256=None)
        kt.append(stream, dict(common, type='game', preparation='conversion timeout'))
        for backend in backends:
            kt.append(stream, dict(common, backend=backend, outcome='conversion timeout', final_pair=None))

    with path.open('wb') as stream:
        kt.append(stream, header)
        attempt(stream, GAME, 1, (*kt.BACKENDS, name))
        # Either the optional backend never ran on the second game, or a retry was interrupted after
        # the standard backends and cleared every outcome the optional backend had.
        attempt(stream, 'other.gm', 1, (*kt.BACKENDS, name) if retried else kt.BACKENDS)
        if retried:
            attempt(stream, GAME, 2, kt.BACKENDS)
            attempt(stream, 'other.gm', 2, kt.BACKENDS)
    monkeypatch.setattr(maps, 'release_games', lambda _: set(games))
    for flags, code in [(['--backends', *kt.BACKENDS], 0), ([], 1)]:
        monkeypatch.setattr(sys, 'argv', ['kt_heatmap.py', '--set', 'keiren', '--output', str(path),
                                          '--validate', *flags])
        with pytest.raises(SystemExit) as result:
            kt.main()
        assert result.value.code == code, capsys.readouterr().out


@native
@pytest.mark.parametrize('name', (*kt.BACKENDS, *kt.ZIELONKA))
def test_verified_stats_only(name):
    binary, *flags, fmt = live_commands([name])[name]
    assert fmt == '--format=stats'
    cli = [BUILD / binary, *flags]
    game = ROOT / 'tests/games/strahler_two.pg'
    def run(*options):
        return subprocess.run([*cli, *options, game], capture_output=True, timeout=5)
    dot = run('--stats')
    stats = run(fmt)
    assert dot.returncode == stats.returncode == 0
    assert dot.stdout and stats.stdout == b''
    assert stats.stderr == dot.stderr and b'start:' in stats.stderr
    rejected = run(fmt, '--no-verify')
    assert rejected.returncode == 2 and b'verification' in rejected.stderr


def test_unequal_ad_ks(tmp_path):
    stats = tmp_path / 'rounds'
    stats.write_text('iter-shave: round=1 t=0 shaved=1 even=1 odd=0\n'
                     'iter-shave: round=2 t=1 shaved=3 even=1 odd=2\n'
                     'lifting even: H=1 K=1 t=1\nlifting odd: H=2 K=2 t=1\n'
                     'start: vertex=0 winner=even\n')
    row = kt.stats_summary('lifting-adaptive+iter', stats, 'complete', 4)
    assert row['pairs_used'] == [(1, 0), (2, 1)]
    assert row['final_pair'] == [2, 1] and row['won'] == [2, 2]


def check_journal_floor_stats(name, commands, stats, journal, replayed):
    recorded = json.loads(journal.read_bytes().splitlines()[-1])
    assert recorded.get('floor_stats_scope') == replayed.get('floor_stats_scope')
    if '-floors' not in name:
        assert not {'floor_stats_scope', 'floored_vertices', 'floor_seconds'} & replayed.keys()
        return
    base = commands[name.replace('-floors', '')]
    assert commands[name] == [*base[:-1], '--prefix-floors', base[-1]]
    report = stats.read_text()
    passes = re.findall(r'floored_vertices=(\d+) floor_seconds=([\d.]+)', report)
    last_round = int(re.findall(r'^strahler: round=(\d+)', report, re.MULTILINE)[-1])
    iters = name.endswith('+iter')
    assert replayed['floor_stats_scope'] == ('all_rounds' if iters else 'terminal_round')
    assert last_round > 1 and len(passes) == 2 * (last_round if iters else 1)
    assert passes and replayed['floored_vertices'] == sum(int(count) for count, _ in passes) > 0
    assert replayed['floor_seconds'] == pytest.approx(sum(float(seconds) for _, seconds in passes))


def test_interrupted_prefix_floor_stats(tmp_path):
    name = 'pm-strahler-skip-chain-tab-floors+iter'
    stats = tmp_path / 'stats'
    stats.write_text('even: k=1 t=0 depth=1 non_top=0 attracted=0 floored_vertices=2 floor_seconds=0.125\n'
                     'odd: k=1 t=0 depth=1 non_top=0 attracted=0 floored_vertices=1 floor_seconds=')
    totals = kt.stats_summary(name, stats, 'timeout', 2)
    assert totals == dict(floored_vertices=2, floor_seconds=0.125, floor_stats_scope='all_rounds')
    common = dict(game=GAME, attempt=1, pg_sha256='a' * 64)
    state, runs = {}, {name: {}}
    maps.apply_record(state, runs, dict(common, type='game', preparation='ready', reference={'start_winner': 'even'}))
    row = dict(common, backend=name, outcome='timeout', final_pair=None)
    for bad in [dict(floor_seconds=0), dict(totals, floored_vertices=-1),
                dict(totals, floor_seconds=float('nan')), dict(totals, floor_stats_scope='terminal_round')]:
        with pytest.raises(ValueError, match='prefix floor stats'):
            maps.apply_record(state, runs, row | bad)
    maps.apply_record(state, runs, row | totals)

    legacy = dict(totals)
    del legacy['floor_stats_scope']
    maps.apply_record(state, runs, dict(row, **legacy, retry=True))
    assert runs[name][GAME]['floor_stats_scope'] == 'all_rounds'


@native
@pytest.mark.parametrize('name', kt.SKIP_CHAIN)
def test_skip_chain_stats_round_trip(tmp_path, name):
    assert name not in kt.commands()
    commands = live_commands(kt.SUPPORTED_BACKENDS)
    if name == 'lifting-sym-skip-chain-tab+iter':
        assert commands[name] == ['pg2adot', '--algorithm=lifting-sym', '--iter-shave', '--search=skip-chain-tab',
                                  '--max-host-leaves=18446744073709551615', '--format=stats']
        assert maps.LABELS[name] == 'AD-sym skip-chain-tab + iter'
    binary, *flags = commands[name]
    source = ROOT / 'tests/games/shave_strahler_three.pg'
    stats = tmp_path / 'stats'
    with stats.open('w') as stream:
        subprocess.run([BUILD / binary, *flags, source], stderr=stream, timeout=5, check=True)
    row = kt.stats_summary(name, stats, 'complete', 17)
    order = kt.SKIP_CHAIN[name]
    pm = name.startswith('pm-')
    if order == 'skip-chain-scc':
        expected = [(1, 0), (3, 2)]
        assert row['scc_probe'] == [3, 2]
    elif order == 'skip-chain-tab':
        expected = [(1, 0), (4, 1), (4, 2), (4, 3)] if pm else [(1, 0), (3, 1), (3, 2)]
    else:
        expected = [(1, 0), (2, 1), (2, 2), (2, 3), (2, 4), (3, 0), (3, 1), (3, 2)]
        if pm:
            expected.append((3, 3))
    if not pm:
        assert f'{order.capitalize()} search: complete' in stats.read_text()
        assert f'search={order} budget_exhausted=no' in stats.read_text()
    assert row['pairs_used'] == expected and row['final_pair'] == list(expected[-1])
    assert row['won'] == [16, 1]

    journal = tmp_path / 'journal'
    common = dict(game=GAME, attempt=1, pg_sha256=sha256(source.read_bytes()).hexdigest())
    header = HEADER | dict(commands=commands)
    with journal.open('a+b') as stream:
        state, runs = kt.resume(stream, header)
        kt.record(stream, state, runs, dict(common, type='game', preparation='ready', vertices=17,
                                            reference=dict(start_winner='even')))
    assert tuple(maps.read_recording(journal, 'keiren')[1]) == kt.BACKENDS
    with journal.open('a+b') as stream:
        state, runs = kt.resume(stream, header)
        kt.record(stream, state, runs, dict(common, backend=name, outcome='complete', **row))
    _, runs = maps.read_recording(journal, 'keiren')
    assert tuple(runs) == (*kt.BACKENDS, name)
    check_journal_floor_stats(name, commands, stats, journal, runs[name][GAME])
    assert maps.visited_maxima(runs[name]) == tuple(map(max, zip(*expected)))
    assert runs[name][GAME]['winner_check'] == 'reference'
    invalid = [expected[1:]]
    if order == 'skip-chain-scc':
        invalid += [[expected[0], (2, 3), *expected[1:]], [*expected[:2], *expected[1:]]]
        for probe in ([2, 1], None):
            with pytest.raises(ValueError, match='Invalid round history'):
                maps.check_completion(dict(row, backend=name, game=GAME, scc_probe=probe), 17)
    for history in invalid:
        with pytest.raises(ValueError, match='Invalid round history'):
            maps.check_completion(dict(row, backend=name, game=GAME, pairs_used=history), 17)


@native
@pytest.mark.parametrize('cap,probe,history', [
    ('--tree-k=2', [2, 2], [(1, 0), (2, 2), (2, 1), (2, 3), (2, 4)]),
    ('--max-host-leaves=9', None, [(1, 0), (3, 1), (2, 1)]),
    ('--max-host-leaves=0', None, []),
])
def test_scc_capped_journal_round_trip(tmp_path, cap, probe, history):
    name = 'lifting-skip-chain-scc+iter'
    source = ROOT / 'tests/games/shave_strahler_three.pg'
    binary, *flags = kt.commands([name])[name]
    command = [BUILD / binary, *flags, cap]
    result = kt.solve(name, command, source, tmp_path, 5, 17, lambda: None, 1 << 20)
    assert result['outcome'] == 'partial'
    assert result['scc_probe'] == probe and result['pairs_used'] == history

    path = tmp_path / 'journal'
    header = HEADER | dict(commands={name: [binary, *flags, cap]})
    common = dict(game=GAME, attempt=1, pg_sha256=sha256(source.read_bytes()).hexdigest())
    with path.open('a+b') as stream:
        state, runs = kt.resume(stream, header)
        kt.record(stream, state, runs, dict(common, type='game', preparation='ready', vertices=17,
                                            reference=dict(start_winner='even')))
        row = dict(common, backend=name, **result)
        with pytest.raises(ValueError, match='Invalid round history'):
            kt.record(stream, state, runs, dict(row, pairs_used=[(1, 0), *history[2:]]), command)
        if history:
            for outcome in ('partial', 'timeout'):
                with pytest.raises(ValueError, match='Invalid round history'):
                    kt.record(stream, state, runs, dict(row, outcome=outcome, pairs_used=history[:-1]), command)
        kt.record(stream, state, runs, row, command)
        _, resumed = kt.resume(stream, header)
    _, recorded = maps.read_recording(path, 'keiren')
    assert recorded[name][GAME] == resumed[name][GAME]


@pytest.mark.parametrize('outcome', ['timeout', 'partial'])
@pytest.mark.parametrize('probe', [None, [3, 2]])
def test_scc_journal_checks_unfinished_history(outcome, probe):
    name = 'lifting-skip-chain-scc+iter'
    common = dict(game=GAME, attempt=1, pg_sha256='a' * 64)
    checkpoint = dict(common, type='game', preparation='ready', vertices=17,
                      compact_maximum=4, reference={'start_winner': 'even'})
    row = dict(common, backend=name, outcome=outcome, final_pair=None, scc_probe=probe)
    expected = [(1, 0), (3, 2), (3, 1)] if probe else [(1, 0), (3, 1), (3, 2)]

    def replay(history):
        maps.apply_record({GAME: checkpoint}, {name: {}}, dict(row, pairs_used=history))

    replay(expected[:2])
    replay(expected)
    if outcome == 'timeout':
        replay(expected[:1])  # The stats stream can end before the probe round is printed.
    for history in (expected[1:], [expected[0], expected[2]], [*expected, expected[1]],
                    [*expected[:2], (2, 1)]):
        with pytest.raises(ValueError, match='Invalid round history'):
            replay(history)


def test_scc_timeout_stats_keep_the_report_and_prefix(tmp_path):
    name = 'lifting-skip-chain-scc+iter'
    path = tmp_path / 'stats'
    rounds = ('lifting: vertices=17 t_full=4 result=complete height=3\n'
              'iter-shave: round=1 k=1 t=0 shaved=0 even=0 odd=0\n')
    for report, probe, t in [('r=3 probe=(3,2)', [3, 2], 2), ('r=1 probe=none', None, 1)]:
        path.write_text(f'scc-rank: {report}\n{rounds}iter-shave: round=2 k=3 t={t} shaved=0 even=0 odd=0\n')
        row = kt.stats_summary(name, path, 'timeout', 17)
        assert row == dict(scc_probe=probe, schedule_bounds=[3, 4], pairs_used=[(1, 0), (3, t)])
        recording = dict(row, backend=name, game=GAME, outcome='timeout')
        maps.check_measurement(recording, None, None)
        with pytest.raises(ValueError, match='schedule bounds'):
            maps.check_measurement(recording, 8, 4)
    for report in ('scc-rank: r=1 probe=(3,2)\n', 'scc-rank: incomplete\n',
                   'scc-rank: r=3 probe=(3,2)\nscc-rank: r=1 probe=none\n'):
        path.write_text(report + rounds)
        with pytest.raises(ValueError, match='SCC'):
            kt.stats_summary(name, path, 'timeout', 17)


@pytest.mark.parametrize('vertices,command,probe', [
    (17, [], [7, 6]),
    (17, [], [6, 4]),
    (None, ['--tree-k=2'], [3, 2]),
])
def test_scc_timeout_checks_known_caps(tmp_path, vertices, command, probe):
    name = 'lifting-skip-chain-scc+iter'
    path = tmp_path / 'stats'
    path.write_text(f'scc-rank: r=7 probe=({probe[0]},{probe[1]})\n')
    with pytest.raises(ValueError, match='SCC probe'):
        kt.stats_summary(name, path, 'timeout', vertices, command)
    row = dict(game=GAME, backend=name, outcome='timeout', scc_probe=probe)
    with pytest.raises(ValueError, match='SCC probe'):
        maps.check_measurement(row, vertices, None, command)


# Endpoints, recorded histories and visited maxima on shave_strahler_three.pg (17 vertices, t_max=4).
EXTRA_EXPECTED = {
    'lifting-adaptive': ([3, 2], None, (3, 2)),
    'pm-strahler-floors': ([3, 3], None, (3, 3)),
    'pm-strahler-lexicographic': ([3, 3], maps.lexicographic_order(3, 3, 4), (3, 4)),
    'lifting-sym-lexicographic': ([3, 2], None, (3, 4)),
    'lifting-sym-lexicographic+iter': ([3, 2], maps.lexicographic_order(3, 2, 4), (3, 4)),
}


@native
@pytest.mark.parametrize('name', (*maps.EXTRA, 'pm-strahler-floors'))
def test_extra_backend_stats_round_trip(tmp_path, name):
    assert name not in kt.commands()
    commands = live_commands(kt.SUPPORTED_BACKENDS)
    binary, *flags = commands[name]
    source = ROOT / 'tests/games/shave_strahler_three.pg'
    stats = tmp_path / 'stats'
    with stats.open('w') as stream:
        subprocess.run([BUILD / binary, *flags, source], stderr=stream, timeout=5, check=True)
    row = kt.stats_summary(name, stats, 'complete', 17)
    endpoint, history, maxima = EXTRA_EXPECTED[name]
    assert row['final_pair'] == endpoint and row['won'] == [16, 1]
    assert row['pairs_used'] == history

    journal = tmp_path / 'journal'
    common = dict(game=GAME, attempt=1, pg_sha256=sha256(source.read_bytes()).hexdigest())
    header = HEADER | dict(commands=commands)
    with journal.open('a+b') as stream:
        state, runs = kt.resume(stream, header)
        kt.record(stream, state, runs, dict(common, type='game', preparation='ready', vertices=17,
                                            reference=dict(start_winner='even')))
        kt.record(stream, state, runs, dict(common, backend=name, outcome='complete', **row))
    _, runs = maps.read_recording(journal, 'keiren')
    assert tuple(runs) == (*kt.BACKENDS, name)
    check_journal_floor_stats(name, commands, stats, journal, runs[name][GAME])
    assert runs[name][GAME]['winner_check'] == 'reference'
    assert maps.visited_maxima(runs[name]) == maxima


def stats_file(tmp_path, *lines):
    path = tmp_path / 'stats'
    path.write_text(''.join(line + '\n' for line in (*lines, 'start: vertex=0 winner=even')))
    return path


def test_lexicographic_shaving_rounds_recover_k(tmp_path):
    # t_max=2 on four vertices. (t, shaved) per pass.
    rounds = [(0, 1), (0, 0), (1, 0), (2, 0), (0, 0), (1, 0), (2, 0), (0, 2), (0, 0), (1, 1)]
    lines = [f'iter-shave: round={i} t={t} shaved={n} even={n} odd=0' for i, (t, n) in enumerate(rounds, 1)]
    sides = [f'lifting-sym {p}: H=3 K=3 t=1' for p in kt.PLAYERS]
    search = 'Lexicographic search: complete at (K,t)=(3,1)'
    row = kt.stats_summary('lifting-sym-lexicographic+iter', stats_file(tmp_path, search, *lines, *sides),
                           'complete', 4)
    assert row['pairs_used'] == maps.lexicographic_order(3, 1, 2)
    assert row['final_pair'] == [3, 1] and row['won'] == [4, 0]
    maps.check_completion(dict(row, backend='lifting-sym-lexicographic+iter', game=GAME), 4)
    with pytest.raises(ValueError, match='lexicographic order'):
        # A productive pass must repeat its pair.
        kt.stats_summary('lifting-sym-lexicographic+iter',
                         stats_file(tmp_path, search, lines[0], lines[-1].replace('shaved=1 even=1', 'shaved=3 even=3'),
                                    *sides), 'complete', 4)
    with pytest.raises(ValueError, match='Search line'):
        kt.stats_summary('lifting-sym-lexicographic+iter',
                         stats_file(tmp_path, search.replace('(3,1)', '(2,1)'), *lines, *sides), 'complete', 4)


def test_ad_sym_endpoint_comes_from_search_line(tmp_path):
    sides = [f'lifting-sym {p}: H=4 K=2 t=1 region={4 * (p == "even")}' for p in kt.PLAYERS]
    search = 'Lexicographic search: complete at (K,t)=(2,1)'
    row = kt.stats_summary('lifting-sym-lexicographic', stats_file(tmp_path, search, *sides), 'complete', 4)
    assert row['final_pair'] == [2, 1] and row['pairs_used'] is None
    with pytest.raises(ValueError, match='Search line'):
        kt.stats_summary('lifting-sym-lexicographic', stats_file(tmp_path, *sides), 'complete', 4)
    # Lexicographic AD-sym does not tie K to t, but K is still each player's capped k.
    maps.check_completion(dict(row, backend='lifting-sym-lexicographic', game=GAME), 4)
    bad = dict(row, parameters={p: dict(H=4, K=k, t=1) for p, k in zip(kt.PLAYERS, (2, 1))})
    with pytest.raises(ValueError, match='Invalid final pair'):
        maps.check_completion(dict(bad, backend='lifting-sym-lexicographic', game=GAME), 4)
    with pytest.raises(ValueError, match='Invalid final pair'):  # k beyond t_max + 1
        maps.check_completion(dict(row, backend='lifting-sym-lexicographic', game=GAME,
                                   final_pair=[4, 1], parameters={p: dict(H=4, K=4, t=1) for p in kt.PLAYERS}), 4)


def test_pm_lexicographic_round_counter(tmp_path):
    sides = [f'{p}: k=2 t=1 depth=2 non_top={4 * (p == "even")} attracted=0' for p in kt.PLAYERS]
    # t_max=2 on four vertices: (1,0) (1,1) (1,2) (2,0) (2,1).
    stats = stats_file(tmp_path, 'strahler: round=5 result=complete unresolved=0', *sides)
    row = kt.stats_summary('pm-strahler-lexicographic', stats, 'complete', 4)
    assert row['pairs_used'] == [(1, 0), (1, 1), (1, 2), (2, 0), (2, 1)] and row['final_pair'] == [2, 1]
    maps.check_completion(dict(row, backend='pm-strahler-lexicographic', game=GAME), 4)
    with pytest.raises(ValueError, match='Round counter'):
        kt.stats_summary('pm-strahler-lexicographic',
                         stats_file(tmp_path, 'strahler: round=4 result=complete unresolved=0', *sides),
                         'complete', 4)
    with pytest.raises(ValueError, match='Invalid round history'):
        maps.check_completion(dict(row, backend='pm-strahler-lexicographic', game=GAME,
                                   pairs_used=row['pairs_used'][1:]), 4)


def test_adaptive_ad_without_shaving_ties_k_to_t(tmp_path):
    sides = [f'lifting {p}: H=3 K=2 t=1 region={4 * (p == "even")}' for p in kt.PLAYERS]
    row = kt.stats_summary('lifting-adaptive', stats_file(tmp_path, *sides), 'complete', 4)
    assert row['final_pair'] == [2, 1] and row['pairs_used'] is None
    maps.check_completion(dict(row, backend='lifting-adaptive', game=GAME), 4)
    assert maps.visited_maxima({GAME: dict(row, backend='lifting-adaptive', winner_check='reference')}) == (2, 1)
    bad = dict(row, final_pair=[3, 1], parameters={p: dict(H=3, K=3, t=1) for p in kt.PLAYERS})
    with pytest.raises(ValueError, match='Invalid player parameters'):
        maps.check_completion(dict(bad, backend='lifting-adaptive', game=GAME), 4)
    with pytest.raises(ValueError, match='Unexpected round history'):
        maps.check_completion(dict(row, backend='lifting-adaptive', game=GAME, pairs_used=[[1, 0], [2, 1]]), 4)


@pytest.mark.parametrize('vertices', ['0 0 0 0;\n', '0 0 0 0;\n0 0 0 0;\n',
                                      '0 0 0 0;\n2 0 0 0;\n', '0 0 0 2;\n1 0 0 0;\n'])
def test_invalid_zero_exit_conversion(tmp_path, vertices):
    pg = tmp_path / 'input.part'
    pg.write_text('parity 2;\n' + vertices)
    state = dict(conversion=dict(returncode=0, outcome='complete'))
    outcome = kt.inspect_pg(state, pg, True, args(), lambda: None, 1 << 20)
    assert outcome == 'conversion invalid output'
    assert state['conversion']['outcome'] == 'invalid output' and 'vertices' not in state


@native
def test_restart_after_one_backend(tmp_path):
    work = tmp_path / 'scratch'
    work.mkdir()
    game = 'games/example.gm'
    pg = (ROOT / 'tests/games/strahler_two.pg').read_bytes()
    path = tmp_path / 'journal'
    commands = {name: [BUILD / binary, *flags] for name, (binary, *flags) in live_commands().items()}
    cfg = args('pm-strahler')
    with zipfile.ZipFile(tmp_path / 'inputs', 'w') as archive, path.open('a+b') as stream:
        archive.writestr(game + '.bz2', bz2.compress(pg))
        member = archive.getinfo(game + '.bz2')
        state, rows = kt.resume(stream, HEADER)
        kt.measure_game(cfg, archive, member, game, 'part', work, None, {}, commands,
                        state, rows, stream, lambda: None)
        first = path.read_bytes()
        stream.write(b'{"game":')
    # A stopped worker has published its verified PG and only the first backend row.
    cached = work / ('game-' + sha256(game.encode()).hexdigest())
    cached.mkdir()
    (cached / 'input.pg').write_bytes(pg)
    cfg.backends = ('pm-strahler', 'lifting')
    with path.open('a+b') as stream:
        state, rows = kt.resume(stream, HEADER)
        assert path.read_bytes() == first
        kt.measure_game(cfg, None, member, game, 'part', work, None, {}, commands,
                        state, rows, stream, lambda: None)
        assert path.read_bytes().startswith(first)
        new, = map(json.loads, path.read_bytes()[len(first):].splitlines())
        assert (new['backend'], new['outcome'], new['pg_sha256']) == ('lifting', 'complete', sha256(pg).hexdigest())
        with pytest.raises(ValueError, match='provenance'):
            kt.resume(stream, HEADER | {'jobs': 2})
    _, runs = maps.read_recording(path, 'keiren')
    assert runs['lifting'][game]['reference'] == runs['pm-strahler'][game]['reference']
    with pytest.raises(ValueError, match='differs from checkpoint'):
        maps.apply_record(state, rows, new | {'pg_sha256': '0' * 64})


def test_failed_conversion_resume_and_retry(tmp_path):
    cfg = args('lifting', 'pm-strahler')
    cfg.set = 'syntcomp'
    game = 'example.ehoa'
    hoa = b'HOA: v1\nacc-name: Rabin 1\n'
    checkpoint = dict(type='game', attempt=1, game=game, archive='part', member=game,
                      preparation='conversion timeout', conversion={'outcome': 'timeout'},
                      reference=None, pg_sha256=None, ehoa_sha256=sha256(hoa).hexdigest())
    first = dict(game=game, backend='lifting', attempt=1, pg_sha256=None, final_pair=None,
                 outcome='conversion timeout', seconds=None)
    with zipfile.ZipFile(tmp_path / 'zip', 'w') as archive, (tmp_path / 'journal').open('a+b') as stream:
        archive.writestr(game, hoa)
        member = archive.getinfo(game)
        header = HEADER | {'set': 'syntcomp'}
        for row in (header, checkpoint, first):
            kt.append(stream, row)
        state, runs = kt.resume(stream, header)
        kt.measure_game(cfg, None, member, game, 'part', tmp_path, 'knor', {}, {}, state, runs, stream, lambda: None)
        assert runs['pm-strahler'][game]['outcome'] == 'conversion timeout'
        cfg.retry_failed = True
        cfg.backends = ['pm-strahler']
        kt.measure_game(cfg, archive, member, game, 'part', tmp_path, 'knor', {}, {}, state, runs, stream, lambda: None)
        state, runs = kt.resume(stream, header)
        assert state[game]['conversion']['detail'] == 'Rabin'
        for b in ('lifting', 'pm-strahler'):
            assert runs[b][game]['attempt'] == 2 and runs[b][game]['outcome'] == 'unsupported acceptance'


def test_skip_proofs_and_known_reference():
    index = kt.keiren_index(ROOT / 'keiren/results.csv')
    for b in kt.SUPPORTED_BACKENDS:
        assert kt.skip_reason({'vertices': 1500, 'compact_maximum': 1499}, b) is None
    largest = max(index.values(), key=lambda i: i.get('edges', 0))
    assert all(kt.skip_reason(largest, b) == 'input memory limit' for b in (*kt.BACKENDS, 'zielonka'))
    assert kt.skip_reason({'distinct_priorities': 1025, 'maximum_priority': 1024}, 'lifting') is None
    assert kt.skip_reason({'distinct_priorities': 2000}, 'pm-strahler') is None
    int_max = (1 << (8 * kt.struct.calcsize('i') - 1)) - 1
    assert kt.skip_reason({'compact_maximum': int_max}, 'pm-strahler') == 'PM priority index limit'
    assert kt.skip_reason({'compact_maximum': int_max}, 'lifting') is None
    assert kt.skip_reason({'compact_maximum': 2 * int_max - 3}, 'lifting-sym+iter') == 'Strahler host dimension limit'
    assert kt.skip_reason({'compact_maximum': 2 * int_max}, 'zielonka') is None
    for b in kt.ZIELONKA:
        assert kt.skip_reason({'compact_maximum': 2**64 - 1}, b) == 'Zielonka witness bound limit'
    for game, won in maps.OINK.items():
        ref = kt.reference(dict(game=game, **index[game]), {}, None, args(), lambda: None)
        assert ref['published_start'] == 'odd' and (ref['start_winner'], ref['won']) == ('even', won)


@pytest.mark.parametrize('ref', [{'source': 'zielonka', 'outcome': 'timeout'},
                                 {'source': 'reference_solution', 'start_winner': 'even'}])
def test_cross_checks_before_histograms(ref):
    base = dict(pg_sha256='a' * 64, outcome='complete', final_pair=[1, 0], reference=ref,
                start_winner='even', won=[2, 1])
    runs = {'ad': {'g': base.copy()}, 'pm': {'g': base | {'won': [1, 2]}}}
    maps.adjudicate(runs)
    assert all(rows['g']['winner_check'] == 'contradiction' and not maps.histogram(rows, rows)
               for rows in runs.values())
    runs['pm']['g']['won'] = [2, 1]
    maps.adjudicate(runs)
    assert all(maps.histogram(rows, rows).total() == 1 for rows in runs.values())
    single = {'ad': {'g': base | {'reference': {'outcome': 'timeout'}}}}
    maps.adjudicate(single)
    assert single['ad']['g']['winner_check'] == 'unchecked'


def test_scratch_and_member_failures_leave_later_members_schedulable(tmp_path):
    cfg = args('lifting')
    cfg.set = 'syntcomp'
    cfg.scratch_bytes = 40
    work = tmp_path / 'scratch'
    work.mkdir()
    with zipfile.ZipFile(tmp_path / 'zip', 'w') as archive, (tmp_path / 'journal').open('a+b') as stream:
        state, rows = kt.resume(stream, HEADER | {'set': 'syntcomp'})
        for game, data, expected in [('large', b'X' * 41, 'scratch limit'),
                                     ('bad', b'acc-name:\n', 'member error'),
                                     ('next', b'acc-name: generalized-Buchi 2\n', 'unsupported acceptance')]:
            archive.writestr(game, data)
            kt.measure_game(cfg, archive, archive.getinfo(game), game, 'part', work, 'knor', {}, {},
                            state, rows, stream, lambda: None)
            assert rows['lifting'][game]['outcome'] == expected
            assert rows['lifting'][game]['seconds'] is None
            assert kt.retryable_outcome(state[game]['preparation']) == (game != 'next')
        assert len(rows['lifting']) == 3 and not list(work.iterdir())


def test_reference_mismatch_quarantines_all_raw_pairs():
    row = dict(pg_sha256='a' * 64, outcome='complete', final_pair=[2, 1],
               start_winner='odd', won=[0, 3], reference={'start_winner': 'even'})
    runs = {'ad': {'g': row.copy()}, 'pm': {'g': row.copy()}}
    maps.adjudicate(runs)
    assert all(r['g']['reference_agrees'] is False and r['g']['final_pair'] == [2, 1]
               and not maps.histogram(r, r) for r in runs.values())


def test_native_scratch_limit_is_hard(tmp_path):
    out = tmp_path / 'out'
    limit = 1 << 20
    query = 'import resource; print(*resource.getrlimit(resource.RLIMIT_FSIZE))'
    result = kt.run_native([sys.executable, '-c', query], kt.DEVNULL, out, tmp_path / 'err',
                           5, lambda: None, limit, solver=False)
    assert result['outcome'] == 'complete' and out.read_text().split() == [str(limit)] * 2


def single_vertex_completion(name):
    fields = dict(k=1, depth=1) if name.startswith('pm-') else dict(K=1, H=1)
    t = int(name == 'pm-strahler')
    return dict(outcome='complete', final_pair=[1, t], won=[1, 0], start_winner='even',
                parameters={p: dict(fields, t=t) for p in kt.PLAYERS},
                pairs_used=[[1, 0]] if name in maps.ITERATIVE else None)


def measure_local(tmp_path, cfg, pg):
    path = tmp_path / 'journal'
    work = tmp_path / 'scratch'
    work.mkdir(exist_ok=True)
    with zipfile.ZipFile(tmp_path / 'inputs', 'w') as archive, path.open('a+b') as stream:
        archive.writestr(GAME + '.bz2', bz2.compress(pg))
        state, rows = kt.resume(stream, HEADER)
        offset = stream.tell()
        kt.measure_game(cfg, archive, archive.getinfo(GAME + '.bz2'), GAME, 'part', work, None,
                        {GAME: dict(vertices=1, edges=1, distinct_priorities=1, maximum_priority=0)},
                        live_commands(), state, rows, stream, lambda: None)
    return [json.loads(line) for line in path.read_bytes()[offset:].splitlines()]


def test_restore_failure_preserves_measurements_until_hash_matches(tmp_path, monkeypatch):
    pg = (ROOT / 'tests/games/even_loop.pg').read_bytes()
    cfg = args('pm-strahler')
    calls = []

    def solve(name, command, game, *unused):
        assert game.read_bytes() == pg
        calls.append(name)
        return single_vertex_completion(name)

    monkeypatch.setattr(kt, 'solve', solve)
    measure_local(tmp_path, cfg, pg)
    path = tmp_path / 'journal'
    _, first = maps.read_recording(path, 'keiren')
    cfg.backends = ('pm-strahler', 'lifting')

    def offline(*unused):
        raise OSError('offline')

    with monkeypatch.context() as patch:
        patch.setattr(kt, 'extract', offline)
        failure, = measure_local(tmp_path, cfg, pg)
        assert failure['detail'] == 'offline'
    mismatch, = measure_local(tmp_path, cfg, pg + b'\n')
    assert 'pg_sha256 mismatch' in mismatch['detail']
    for event in (failure, mismatch):
        assert event['type'] == 'restore_failure' and event['backends'] == ['lifting']
        assert event['attempt'] == 1 and event['pg_sha256'] == sha256(pg).hexdigest()
    _, restored = maps.read_recording(path, 'keiren')
    assert restored == first
    assert maps.histogram(restored['pm-strahler'], [GAME]) == {(1, 1): 1}
    new, = measure_local(tmp_path, cfg, pg)
    assert (new['backend'], new['attempt'], new['pg_sha256']) == ('lifting', 1, mismatch['pg_sha256'])
    _, final = maps.read_recording(path, 'keiren')
    assert final['pm-strahler'] == first['pm-strahler']
    assert final['lifting'][GAME]['reference'] == first['pm-strahler'][GAME]['reference']
    assert calls == ['zielonka', 'pm-strahler', 'lifting']


@pytest.mark.parametrize('failed', ['zielonka', 'pm-strahler'])
def test_retry_only_failed_solver_on_pinned_pg(tmp_path, monkeypatch, failed):
    cfg = args(*kt.BACKENDS)
    pg = (ROOT / 'tests/games/even_loop.pg').read_bytes()
    calls = []

    def solve(name, command, game, *unused):
        assert game.read_bytes() == pg
        calls.append(name)
        if name == failed and calls.count(name) == 1:
            return dict(outcome='timeout', seconds=5)
        if failed == 'pm-strahler' and name == 'lifting':
            return dict(outcome='partial', seconds=1)
        return single_vertex_completion(name) | dict(seconds=len(calls))

    monkeypatch.setattr(kt, 'solve', solve)
    records = measure_local(tmp_path, cfg, pg)
    path = tmp_path / 'journal'
    _, first = maps.read_recording(path, 'keiren')
    duplicate, = (r for r in records if r.get('outcome') == 'timeout'
                  or (r.get('reference') or {}).get('outcome') == 'timeout')
    with path.open('a+b') as stream:
        state, rows = kt.resume(stream, HEADER)
        with pytest.raises(ValueError, match='Duplicate record'):
            maps.apply_record(state, rows, duplicate)
    calls_before = len(calls)
    assert measure_local(tmp_path, cfg, pg) == []
    cfg.retry_failed = True
    mismatch, = measure_local(tmp_path, cfg, pg + b'\n')
    assert mismatch['type'] == 'restore_failure' and 'pg_sha256 mismatch' in mismatch['detail']
    assert maps.read_recording(path, 'keiren')[1] == first
    replacement, = measure_local(tmp_path, cfg, pg)
    assert calls[calls_before:] == [failed]
    assert replacement['retry'] and replacement['attempt'] == 1 and replacement['pg_sha256'] == sha256(pg).hexdigest()
    assert replacement.get('backend', replacement.get('type')) == ('reference' if failed == 'zielonka' else failed)
    _, final = maps.read_recording(path, 'keiren')
    for name in kt.BACKENDS:
        row = final[name][GAME]
        if first[name][GAME]['outcome'] == 'partial':
            assert row == first[name][GAME]
            continue
        assert row['winner_check'] == 'reference' and row['outcome'] == 'complete'
        if name != failed:
            assert row['seconds'] == first[name][GAME]['seconds']
    assert measure_local(tmp_path, cfg, pg) == []


def stamp(binary):
    binary.with_suffix('.provenance.json').write_text(json.dumps(dict(
        sha256=kt.sha256(binary), source_commit='a' * 40, patch_sha256='b' * 64)))


@native
def test_zielonka_collection(tmp_path, monkeypatch, capsys):
    for binary in ('pg2adot', 'pg2pmdot'):
        (tmp_path / binary).symlink_to(BUILD / binary)
        stamp(tmp_path / binary)
    monkeypatch.setattr(kt, 'COUNTS', {'keiren': 1})
    monkeypatch.setattr(kt, 'keiren_index', lambda _: {GAME: {}})
    monkeypatch.setattr(maps, 'release_games', lambda _: {GAME})
    monkeypatch.setattr(kt, 'CACHE', tmp_path)

    def collect(path, *backends):
        argv = ['kt_heatmap.py', '--set', 'keiren', '--build-dir', str(tmp_path), '--output', str(path)]
        monkeypatch.setattr(sys, 'argv', argv + (['--backends', *backends] if backends else []))
        kt.main()

    names = ('zielonka', 'zielonka-sym')
    with zipfile.ZipFile(tmp_path / 'inputs', 'w') as archive:
        pg = (ROOT / 'tests/games/shave_strahler_three.pg').read_bytes()
        member = GAME + '.bz2'
        archive.writestr(member, bz2.compress(pg))
        monkeypatch.setattr(kt, 'keiren_members', lambda *_: [(archive, archive.getinfo(member), GAME, 'part')])
        default = tmp_path / 'default.jsonl'
        collect(default)
        header, runs = maps.read_recording(default, 'keiren', strict=True)
        assert tuple(runs) == ('lifting', 'pm-strahler', 'lifting-adaptive+iter', 'pm-strahler-adaptive+iter')
        assert all(GAME in rows for rows in runs.values())
        assert list(header['commands'].items()) == list(published_commands().items())
        hashes = header['collector_sha256']
        assert hashes['kt_heatmap.py'] == 'b8eb34c5faeda74baa046190f2cce1f360257b1406b00e4cf7a3fd84da8a96e8'
        assert hashes['kt_maps.py'] == 'ff626f30a61ed4722e6bf61d29099c410bd128aaab07718c987b7a62d16122b6'
        original = default.read_bytes()
        collect(default, 'zielonka')
        assert default.read_bytes().startswith(original)
        assert json.loads(default.read_bytes()[len(original):])['backend'] == 'zielonka'

        path = tmp_path / 'zielonka.jsonl'
        collect(path, *names)
        header, runs = maps.read_recording(path, 'keiren', backends=names, strict=True)
        assert header['backends'] == list(names)
        assert (header['seconds'], header['memory_bytes']) == (60, 2 << 30)
        for name in names:
            assert header['commands'][name] == ['pg2adot', '--algorithm=' + name, '--format=stats']
            row = runs[name][GAME]
            assert row['reference']['source'] == 'zielonka' and row['winner_check'] == 'reference'
            assert (row['outcome'], row['start_winner'], row['won']) == ('complete', 'even', [16, 1])
            assert row['seconds'] > 0 and row['peak_rss_mib'] > 0 and row['returncode'] == 0
            assert row['final_pair'] is row['parameters'] is row['pairs_used'] is None
        original = path.read_bytes()
        collect(path, 'zielonka')
        assert path.read_bytes() == original
        capsys.readouterr()
        monkeypatch.setattr(sys, 'argv', ['kt_heatmap.py', '--set', 'keiren', '--validate', '--output', str(path)])
        with pytest.raises(SystemExit) as result:
            kt.main()
        assert result.value.code == 0 and '2 of 2 backend outcomes' in capsys.readouterr().out
        path.write_bytes(b''.join(original.splitlines(keepends=True)[:-1]))
        with pytest.raises(SystemExit) as result:
            kt.main()
        assert result.value.code == 1 and '1 of 2 backend outcomes' in capsys.readouterr().out


@pytest.mark.parametrize('name', ['zielonka', 'zielonka-sym'])
def test_validate_zielonka_against_reference(tmp_path, monkeypatch, name):
    path = tmp_path / 'journal'
    common = dict(game=GAME, attempt=1, pg_sha256='a' * 64)
    row = dict(common, backend=name, outcome='complete', final_pair=None, won=[2, 1], start_winner='even')
    monkeypatch.setattr(maps, 'release_games', lambda _: {GAME})
    monkeypatch.setattr(sys, 'argv', ['kt_heatmap.py', '--set', 'keiren', '--output', str(path), '--validate'])
    for winner, won, code in [('even', [2, 1], 0), ('odd', [2, 1], 1), ('even', [1, 2], 1)]:
        with path.open('wb') as stream:
            kt.append(stream, HEADER | dict(commands=kt.commands([name])))
            ref = dict(source='zielonka', start_winner=winner, won=won)
            checkpoint = dict(common, type='game', preparation='ready', vertices=3, reference=ref)
            kt.append(stream, checkpoint)
            kt.append(stream, row)
        with pytest.raises(SystemExit) as result:
            kt.main()
        assert result.value.code == code
    for bad in (dict(won=[3, 1]), dict(final_pair=[1, 0]), dict(parameters={}), dict(pairs_used=[])):
        with pytest.raises(ValueError):
            maps.apply_record({GAME: checkpoint}, {name: {}}, row | bad)


@native
def test_archive_listing_failures_continue_and_recover(tmp_path, monkeypatch, capsys):
    parts = ('unavailable', 'empty', 'later')
    catalog = {name: {} for name in [GAME, *(f'{p}/games/recovered.gm' for p in parts[:2])]}
    monkeypatch.setattr(kt, 'keiren_index', lambda _: catalog)
    monkeypatch.setattr(maps, 'release_games', lambda _: set(catalog))
    monkeypatch.setattr(kt.keiren, 'ARCHIVES', {part: part for part in parts})
    monkeypatch.setattr(kt.keiren, 'remote_zip', lambda part, check: zipfile.ZipFile(tmp_path / part))
    pg = (ROOT / 'tests/games/even_loop.pg').read_bytes()
    for part in parts[1:]:
        with zipfile.ZipFile(tmp_path / part, 'w') as archive:
            if part == 'later':
                archive.writestr(GAME + '.bz2', bz2.compress(pg))
    cfg = args('lifting')
    cfg.build_dir, cfg.games, cfg.max_games = tmp_path, re.compile('example'), 1
    for name in ('pg2adot', 'pg2pmdot'):
        binary = tmp_path / name
        binary.symlink_to(BUILD / name)
        stamp(binary)
    work = tmp_path / 'scratch'
    work.mkdir()
    path = tmp_path / 'journal'
    with path.open('a+b') as stream:
        for backend in ('lifting', 'pm-strahler'):
            cfg.backends = [backend]
            with pytest.raises(ValueError, match='Incomplete campaign.*unavailable, empty'):
                kt.collect(cfg, stream, work, lambda: None)
            rows = list(map(json.loads, path.read_bytes().splitlines()))
            assert rows[-1]['backend'] == backend and rows[-1]['outcome'] == 'complete'
            errors = [r for r in rows if r.get('type') == 'archive_error']
            assert [r['archive'] for r in errors[-2:]] == list(parts[:2])
            assert 'Empty Figshare part' in errors[-1]['detail']
        for part in parts[:2]:
            with zipfile.ZipFile(tmp_path / part, 'w') as archive:
                archive.writestr(f'{part}/games/recovered.gm.bz2', bz2.compress(pg))
        cfg.games, cfg.max_games = re.compile('games/'), None
        kt.collect(cfg, stream, work, lambda: None)
    assert '3 of 3 backend outcomes recorded' in capsys.readouterr().out
    header = json.loads(path.read_bytes().splitlines()[0])
    assert header['commands'] == published_commands()
    hashes = header['collector_sha256']
    for module in (kt.family_pair_plan, kt.gen_host_order):
        assert hashes[Path(module.__file__).name] == kt.sha256(Path(module.__file__))
    _, runs = maps.read_recording(path, 'keiren')
    assert list(runs['lifting']) == [GAME]
    assert len(runs['pm-strahler']) == 3


@pytest.mark.parametrize('dataset', kt.COUNTS)
def test_stats_preflight_rejects_stamped_old_build_before_dataset(tmp_path, monkeypatch, dataset):
    cfg = args('lifting')
    cfg.set, cfg.build_dir = dataset, tmp_path
    for name in ('pg2adot', 'pg2pmdot'):
        binary = tmp_path / name
        binary.write_text('#!/bin/sh\necho "unknown option --format=stats" >&2\nexit 2\n')
        binary.chmod(0o755)
        stamp(binary)
    cfg.knor = tmp_path / 'pg2adot'
    monkeypatch.setattr(kt, 'keiren_index', lambda *_: pytest.fail('opened Keiren index'))
    monkeypatch.setattr(kt, 'keiren_members', lambda *_: pytest.fail('opened dataset'))
    work = tmp_path / 'scratch'
    work.mkdir()
    with (tmp_path / 'journal').open('a+b') as stream:
        with pytest.raises(ValueError, match='--format=stats preflight failed.*unknown option'):
            kt.collect(cfg, stream, work, lambda: None)
        assert stream.tell() == 0


@pytest.mark.parametrize('dataset,expected', [('keiren', 461), ('syntcomp', 213)])
def test_published_universal_hosts(dataset, expected):
    catalog = maps.release_games(dataset)
    header, runs = maps.read_recording(kt.DATA / f'{dataset}.jsonl', dataset, strict=True, catalog=catalog)
    assert maps.campaign_status(dataset, catalog, header['attempted_games'], runs)[0]
    assert all(maps.summary(rows)[3] == 0 for rows in runs.values())
    solved = [r for r in runs['lifting'].values() if r['outcome'] == 'complete']
    assert len(solved) == expected
    for row in solved:
        t = row['vertices'].bit_length() - 1
        assert row['final_pair'][1] == t
        for p in row['parameters'].values():
            assert (p['t'], p['K']) == (t, min(p['H'], t + 1))


def test_replay_checks_completed_pairs_counts_and_game_replacement(tmp_path):
    rows = {b: {} for b in kt.BACKENDS}
    state = {}
    checkpoint = dict(type='game', attempt=1, game=GAME, pg_sha256='a' * 64,
                      vertices=2, preparation='ready', reference={'start_winner': 'even'})
    maps.apply_record(state, rows, checkpoint)
    backend = 'pm-strahler-adaptive+iter'
    row = dict(game=GAME, backend=backend, attempt=1, pg_sha256=checkpoint['pg_sha256'],
               outcome='complete', final_pair=[2, 1], won=[2, 0], start_winner='even',
               parameters={side: dict(k=2, t=1, depth=1) for side in kt.PLAYERS},
               pairs_used=[[1, 0], [1, 1], [2, 0], [2, 1]])
    for change in (dict(final_pair=[1, 1]), dict(pairs_used=[[1, 0]]), dict(won=[3, 0]),
                   dict(won=[3, -1]), dict(start_winner='odd')):
        with pytest.raises(ValueError):
            maps.apply_record(state, rows, row | change)
    for change in (dict(pairs_used=[[1, 0], [2, 1]]),
                   dict(pairs_used=[[1, 0], [1, 2], [2, 0], [2, 1]]),
                   dict(reference={'start_winner': 'odd'}), dict(vertices=3), dict(ehoa_sha256='other')):
        with (tmp_path / 'journal').open('a+b') as stream, pytest.raises(ValueError):
            kt.record(stream, state, rows, row | change)
        assert not (tmp_path / 'journal').read_bytes() and GAME not in rows[backend]
    for name in kt.BACKENDS:
        bad = single_vertex_completion(name)
        t = 0 if name == 'pm-strahler' else 2
        for side in bad['parameters'].values():
            side['t'] = t
        with pytest.raises(ValueError, match='Invalid final pair'):
            maps.check_completion(dict(bad, game=GAME, backend=name, final_pair=[1, t]), 1)
    maps.apply_record(state, rows, row)
    with pytest.raises(ValueError, match='checkpoint sequence'):
        maps.apply_record(state, rows, checkpoint | dict(attempt=2))
    assert rows[backend][GAME]['final_pair'] == [2, 1]


@pytest.mark.parametrize('field,value', [('start_winner', 'even'), ('won', [8, 0])])
def test_game_checkpoint_rejects_measurement_fields(field, value):
    checkpoint = dict(type='game', game=GAME, attempt=1, preparation='ready', pg_sha256='a' * 64,
                      reference={'start_winner': 'even'})
    with pytest.raises(ValueError, match=field):
        maps.apply_record({}, {}, checkpoint | {field: value})


@pytest.mark.parametrize('backend,endpoint,parameters', [
    ('pm-strahler', [4, 3], dict(k=4, t=3, depth=3)),
    ('lifting', [3, 3], dict(K=3, t=3, H=3)),
])
def test_replay_checks_heights_against_compact_maximum(backend, endpoint, parameters):
    common = dict(game=GAME, attempt=1, pg_sha256='a' * 64)
    state, runs = {}, {backend: {}}
    maps.apply_record(state, runs, dict(common, type='game', preparation='ready', vertices=8,
                                       compact_maximum=2, reference={'start_winner': 'even'}))
    row = dict(common, backend=backend, outcome='complete', final_pair=endpoint, start_winner='even',
               won=[8, 0], parameters={side: parameters for side in kt.PLAYERS})
    with pytest.raises(ValueError, match='compact maximum'):
        maps.apply_record(state, runs, row)


@pytest.mark.parametrize('name', ['pm-strahler', 'pm-strahler-floors'])
def test_plain_pm_visited_maxima_include_earlier_trials(name):
    row = dict(backend=name, final_pair=[4, 2], winner_check='reference',
               won=[16, 0], parameters={'odd': {'depth': 3}})
    assert maps.visited_maxima({GAME: row}) == (4, 4)


def test_historical_completion_consistency(tmp_path):
    header = dict(HEADER, schema=1)
    row = dict(single_vertex_completion('lifting'), game=GAME, backend='lifting', vertices=1,
               reference={'start_winner': 'even'}, pg_sha256='a' * 64)
    path = tmp_path / 'old.jsonl'
    with path.open('wb') as stream:
        for record in (header, row):
            kt.append(stream, record)
    assert maps.read_recording(path, 'keiren')[1]['lifting'][GAME]['winner_check'] == 'reference'
    with path.open('ab') as stream:
        kt.append(stream, dict(row, game='other', final_pair=[6, 23]))
    with pytest.raises(ValueError, match='Invalid final pair'):
        maps.read_recording(path, 'keiren')


@native
def test_collect_only_previous_priority_skips(tmp_path, monkeypatch):
    optional = ('lifting-sym-lexicographic', 'lifting-adaptive')
    cfg = args(*optional)
    cfg.only_skipped_in = tmp_path / 'old.jsonl'
    cfg.build_dir = tmp_path
    catalog = {name: {} for name in ('games/a.gm', 'games/b.gm', 'games/c.gm')}
    monkeypatch.setattr(kt, 'COUNTS', {cfg.set: len(catalog)})
    monkeypatch.setattr(kt, 'keiren_index', lambda _: catalog)
    monkeypatch.setattr(maps, 'release_games', lambda _: set(catalog))
    monkeypatch.setattr(kt.keiren, 'ARCHIVES', {'part': 'part'})
    monkeypatch.setattr(kt.keiren, 'remote_zip', lambda part, check: zipfile.ZipFile(tmp_path / part))
    for name in ('pg2adot', 'pg2pmdot'):
        binary = tmp_path / name
        binary.symlink_to(BUILD / name)
        stamp(binary)
    pg = (ROOT / 'tests/games/even_loop.pg').read_bytes()
    with zipfile.ZipFile(tmp_path / 'part', 'w') as archive, cfg.only_skipped_in.open('wb') as stream:
        kt.append(stream, HEADER | dict(commands=kt.commands((*kt.BACKENDS, *optional))))
        for game in catalog:
            archive.writestr(game + '.bz2', bz2.compress(pg))
            row = dict(game=game, attempt=1, pg_sha256=sha256(pg).hexdigest())
            kt.append(stream, row | dict(type='game', preparation='ready',
                                         compact_maximum=2**63 if game == 'games/c.gm' else 1500,
                                         reference={'source': 'zielonka', 'outcome': 'priority depth limit'}))
            for backend in (*kt.BACKENDS, *optional):
                skip = (game, backend) in [('games/a.gm', optional[0]), ('games/b.gm', optional[1]),
                                           ('games/c.gm', optional[0])]
                kt.append(stream, row | dict(backend=backend, final_pair=None,
                                             outcome='priority depth limit' if skip else 'timeout'))
    source = cfg.only_skipped_in.read_bytes()
    selected, digest = kt.previously_skipped(cfg.only_skipped_in, cfg.set, [optional[0]])
    assert set(selected) == {'games/a.gm'} and digest == sha256(source).hexdigest()
    output = tmp_path / 'supplement.jsonl'
    monkeypatch.setattr(kt, 'CACHE', tmp_path)
    monkeypatch.setattr(kt, 'DEFAULT_BUILD', cfg.build_dir)
    monkeypatch.setattr(sys, 'argv', ['kt_heatmap.py', '--set', cfg.set, '--only-skipped-in',
                                      str(cfg.only_skipped_in), '--output', str(output)])
    kt.main()
    first = output.read_bytes()
    kt.main()
    header, runs = maps.read_recording(output, cfg.set, strict=True)
    assert header['only_skipped_in_sha256'] == sha256(source).hexdigest()
    assert {b: list(runs[b]) for b in cfg.backends} == {optional[0]: ['games/a.gm'], optional[1]: ['games/b.gm']}
    assert all(r['outcome'] == 'complete' for rows in runs.values() for r in rows.values())
    assert output.read_bytes() == first and cfg.only_skipped_in.read_bytes() == source
    monkeypatch.setattr(sys, 'argv', ['kt_heatmap.py', '--set', cfg.set, '--validate', '--output', str(output)])
    with pytest.raises(SystemExit) as exc:
        kt.main()
    assert exc.value.code == 0
    sys.argv.extend(['--backends', 'pm-strahler'])
    with pytest.raises(SystemExit) as exc:
        kt.main()
    assert exc.value.code == 1
    alias = tmp_path / 'same-journal'
    os.link(cfg.only_skipped_in, alias)
    monkeypatch.setattr(kt, 'CACHE', tmp_path)
    monkeypatch.setattr(sys, 'argv', ['kt_heatmap.py', '--set', cfg.set, '--only-skipped-in',
                                      str(cfg.only_skipped_in), '--output', str(alias)])
    with pytest.raises(SystemExit) as exc:
        kt.main()
    assert exc.value.code == 2 and cfg.only_skipped_in.read_bytes() == source


@pytest.mark.parametrize('which', ['source', 'output'])
def test_journal_inside_work_dir(tmp_path, monkeypatch, which):
    output = tmp_path / 'supplement.jsonl'
    key = sha256(os.fsencode(output)).hexdigest()
    work = tmp_path / ('kt-' + key)
    work.mkdir()
    source = (work if which == 'source' else tmp_path) / 'old.jsonl'
    source.write_bytes(b'old journal\n')
    if which == 'output':
        alias = work / 'journal'
        alias.symlink_to(output)
        output = alias
    monkeypatch.setattr(sys, 'argv', ['kt_heatmap.py', '--set', 'keiren', '--only-skipped-in',
                                      str(source), '--output', str(output), '--scratch-dir', str(tmp_path)])
    with pytest.raises(SystemExit) as exc:
        kt.main()
    assert exc.value.code == 2 and source.read_bytes() == b'old journal\n'
    assert not output.exists()


@native
def test_resume_78d336b_recording(tmp_path, monkeypatch):
    cfg = args('lifting')
    cfg.build_dir, cfg.games, cfg.max_games = tmp_path, re.compile(''), None
    stamps = {}
    for name in ('pg2adot', 'pg2pmdot'):
        binary = tmp_path / name
        binary.symlink_to(BUILD / name)
        stamp(binary)
        stamps[name] = json.loads(binary.with_suffix('.provenance.json').read_text())
    # Reconstruct the schema-2 Keiren header, including the whole-file SHA-256s
    # of 78d336b. This fixture also works in a source archive without Git.
    header = dict(schema=2, set='keiren', seconds=cfg.seconds, jobs=1, memory_bytes=2 << 30,
                  scratch_bytes=cfg.scratch_bytes, reserve_bytes=64 << 20, expected_games=1,
                  commands=published_commands(), binaries=stamps, pm_backend='simd',
                  machine=kt.keiren.machine_info(), metadata_seconds=cfg.seconds,
                  release='10.6084/m9.figshare.6004130.v1', archives=kt.keiren.ARCHIVES,
                  reference_column='keiren/results.csv:reference_solution',
                  reference_csv_sha256=kt.sha256(ROOT / 'keiren/results.csv'), collector_sha256={
                      'kt_heatmap.py': '471f86634debcc067b61bcec0ff8ab1ff9434d58049598e9e96385be7067ecd9',
                      'kt_maps.py': '24ae8dc7cd09f25a62c4708fcf2ddc3cd761a8aeaadc158841b9b16265703edf',
                      'gen_decomp.py': 'b2f8362453f0c90d1aef2e06d0bb71d67e33dc17d22ddaf95cf29fd9b99c0ee2',
                      'gen_keiren.py': '3ab917928e9bc11f541d9dcfd6cd34ec1d17b6fb4fe20f5c75601adb01ef84f4',
                      'family_pair_plan.py': '20ba27f3f9eeab22803d29f455f40f5360195666785849807de2107d1ab9d843',
                      'gen_host_order.py': '8835ae97904dacaf06f30620b5dceb567490099a676ec923d9f04120b0005070',
                  })
    catalog = {GAME: {}}
    monkeypatch.setattr(kt, 'COUNTS', {'keiren': 1})
    monkeypatch.setattr(kt, 'keiren_index', lambda _: catalog)
    monkeypatch.setattr(maps, 'release_games', lambda _: set(catalog))
    monkeypatch.setattr(kt, 'keiren_members', lambda *_: [(None, None, GAME, 'part')])
    common = dict(game=GAME, attempt=1, pg_sha256='a' * 64)
    with (tmp_path / 'journal').open('w+b') as stream:
        kt.append(stream, header)
        kt.append(stream, dict(common, type='game', preparation='ready', compact_maximum=1500,
                               reference={'outcome': 'priority depth limit'}))
        kt.append(stream, dict(common, backend='lifting', outcome='priority depth limit', final_pair=None))
        stream.seek(0)
        old = stream.read()
        work = tmp_path / 'work'
        work.mkdir()
        kt.collect(cfg, stream, work, lambda: None)
        stream.seek(0)
        assert stream.read() == old
        cfg.seconds += 1
        with pytest.raises(ValueError, match='provenance or limits differ'):
            kt.collect(cfg, stream, work, lambda: None)


def test_skip_policy_is_outside_measurement_fingerprint(tmp_path):
    collector = tmp_path / 'kt_heatmap.py'

    def digest(policy, measurement):
        collector.write_text(f'def skip_reason(row):\n    return {policy!r}\n'
                             f'def solve(game):\n    return {measurement!r}\n')
        return kt.collector_digest(collector)

    assert digest(None, 1) == digest('priority depth limit', 1)
    assert digest(None, 1) != digest(None, 2)


def test_published_keiren_extra_backfill_selection():
    targets, _ = kt.previously_skipped(kt.DATA / 'keiren-extra.jsonl', 'keiren', ())
    assert sum(map(len, targets.values())) == 345


def test_backfill_append_during_selection(tmp_path, monkeypatch):
    source = tmp_path / 'old.jsonl'
    row = dict(game=GAME, attempt=1, pg_sha256='a' * 64)
    with source.open('wb') as stream:
        kt.append(stream, HEADER)
        kt.append(stream, row | dict(type='game', preparation='ready', compact_maximum=1500,
                                     reference={'outcome': 'priority depth limit'}))
        kt.append(stream, row | dict(backend='lifting', outcome='priority depth limit', final_pair=None))
    before = source.read_bytes()
    read_recording = maps.read_recording

    def append_then_read(*args, **kwargs):
        with source.open('ab') as stream:
            kt.append(stream, row | dict(backend='pm-strahler', outcome='priority depth limit', final_pair=None))
        return read_recording(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(maps, 'read_recording', append_then_read)
        targets, digest = kt.previously_skipped(source, 'keiren', ())
    assert targets == {GAME: {'lifting': row['pg_sha256']}} and digest == sha256(before).hexdigest()
    targets, digest = kt.previously_skipped(source, 'keiren', ())
    assert set(targets[GAME]) == {'lifting', 'pm-strahler'} and digest == sha256(source.read_bytes()).hexdigest()
