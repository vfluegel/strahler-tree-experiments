"""ctypes/CLI equivalence, reversible replay, original checks, and ownership."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from importlib import reload
import json
import locale
import os
import shutil
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import strahler
from strahler import _native
from trace_replay import Replay
from otj22 import hk
from test_json import SLOW
from game_cases import EXAMPLES as EXAMPLE_NAMES, even_self_loops
from gen_decomp import BACKENDS, player_stats

ROOT = Path(__file__).resolve().parents[1]
BUILD = Path(os.environ.get('STRAHLER_BUILD_DIR', ROOT / 'build'))


def cli(name, args, text):
    return subprocess.run([str(BUILD / name), *args], input=text, text=True,
                          capture_output=True, timeout=1800)


def as_dict(node):
    return None if node is None else node.to_dict()


@pytest.mark.parametrize('algorithm,search', [('lifting', 'skip-chain-scc'),
                                              ('lifting-sym', 'skip-chain-tab'),
                                              ('strahler', 'skip-chain-tab')])
def test_default_search_matches_explicit(algorithm, search):
    text = (ROOT / 'tests/games/shave_strahler_three.pg').read_text()
    with strahler.Game.from_text(text) as game:
        options = dict(search=search, iter_shave=True)
        if algorithm == 'strahler':
            def rounds(**flags):
                rows = strahler.progress_measures(game, **flags)['rounds']
                for row in rows:
                    for tree in row['trees']:
                        assert tree.pop('floor_seconds') >= 0
                return rows
            assert rounds() == rounds(prefix_floors=True, **options)
            cold = strahler.progress_measures(game, prefix_floors=False)['rounds']
            assert cold == strahler.progress_measures(game, **options)['rounds']
        else:
            implicit = strahler.trace(game, algorithm)
            explicit = strahler.trace(game, algorithm, **options)
            header = implicit.events[0]
            assert header['default_search'] == search
            assert implicit.events[1:] == explicit.events[1:]
            assert implicit.state(-1).trees == explicit.result.trees
            with pytest.raises(AssertionError):
                Replay().apply(dict(header, options=[*header['options'], '--no-iter-shave']))


@pytest.mark.parametrize('tool,algorithm,flags,fixture,golden', [
    ('pg2adot', algorithm, ['--no-iter-shave'], 'ordered_two_children', 'pg2adot_counts.out')
    for algorithm in ('lifting', 'lifting-sym')
] + [('pg2pmdot', 'strahler', ['--no-iter-shave', '--no-prefix-floors', '--stats', '--format=leaves'],
      'pm_cycle', 'pm_strahler_stats.out')])
def test_original_output_bytes(tool, algorithm, flags, fixture, golden):
    run = subprocess.run([BUILD / tool, '--algorithm=' + algorithm, *flags, ROOT / f'tests/games/{fixture}.pg'],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True)
    assert run.stdout == (ROOT / 'tests/golden' / golden).read_bytes()


@pytest.mark.parametrize('path,expected', [
    ('tests/games/shave_strahler_three.pg', [3, 1]),
    pytest.param('examples/cabp_swp.ehoa.pg', [0, 2], marks=pytest.mark.slow),
])
def test_exact_decomposition(path, expected):
    with strahler.Game.from_file(ROOT / path) as game:
        result = strahler.decompose(game, 'exact')
        assert result.complete and [t['strahler'] for t in result.metrics['trees']] == expected
        for p in (0, 1):
            assert strahler.check(game, result.trees[p], p, result.regions[p]).ok
        with pytest.raises(strahler.StrahlerError, match='trace'):
            strahler.trace(game, 'exact')


def test_exact_options():
    with strahler.Game.from_file(ROOT / 'tests/games/split_winners.pg') as game:
        assert all(strahler.decompose(game, 'exact', iter_shave=False).trees)
        with pytest.raises(strahler.StrahlerError, match='Lifting options'):
            strahler.decompose(game, 'exact', iter_shave=True)
        for player in ('even', 'odd'):
            with pytest.raises(strahler.StrahlerError, match='--player=both'):
                strahler.decompose(game, 'exact', player=player)


def test_original_pm_queue_on_singleton():
    # The explicit ratio order excludes t=1 when floor(log2(n)) is zero.
    text = '0 0 0 0;'
    assert cli('pg2pmdot', ['--search=ratio'], text).returncode == 4
    with strahler.Game.from_text(text) as game:
        row, = strahler.progress_measures(game, iter_shave=False, prefix_floors=False)['rounds']
        assert row['complete'] and row['trees'][0]['parameters']['t'] == 1


@pytest.mark.parametrize('radix,names', [(',', ('de_DE.UTF-8', 'fr_FR.UTF-8', 'nl_NL.UTF-8')),
                                        ('.', ('C.UTF-8', 'C.utf8'))])
def test_json_numeric_locale(radix, names):
    previous = locale.setlocale(locale.LC_NUMERIC)
    try:
        for name in names:
            try:
                locale.setlocale(locale.LC_NUMERIC, name)
            except locale.Error:
                continue
            if locale.localeconv()['decimal_point'] == radix:
                break
        else:
            pytest.skip(f'no installed locale among {names}')
        with strahler.Game.from_text((ROOT / 'tests/games/pm_cycle.pg').read_text()) as game:
            pm = strahler.progress_measures(game, prefix_floors=True)
            assert pm['rounds'][0]['trees'][0]['floor_seconds'] >= 0
            metrics = strahler.decompose(game).metrics['trees'][0]
            assert metrics['mean_internal_arity'] >= 0 and metrics['mean_leaf_depth'] >= 0
        assert locale.localeconv()['decimal_point'] == radix
    finally:
        locale.setlocale(locale.LC_NUMERIC, previous)


EXAMPLES = [pytest.param(path, backend, id=f'{path.name}/{backend.name}',
                         marks=pytest.mark.slow if (path.name, backend.name) in SLOW else ())
            for path in (ROOT / 'examples' / name for name in EXAMPLE_NAMES) for backend in BACKENDS]


@pytest.mark.parametrize('path,backend', EXAMPLES)
def test_examples_match_cli_bytes(path, backend):
    text = path.read_text()
    options = list(backend.options)
    flags = ['--format=json', *options]
    expected = cli(backend.binary, flags, text)
    with strahler.Game.from_text(text) as game:
        if expected.returncode:
            with pytest.raises(strahler.StrahlerError) as failure:
                if backend.binary == 'pg2adot':
                    strahler.decompose(game, args=options)
                else:
                    strahler.progress_measures(game, args=options)
            assert failure.value.status == expected.returncode
            return
        if backend.binary == 'pg2adot':
            result = strahler.decompose(game, args=options)
            assert result.to_json() == expected.stdout
            for p in range(2):
                assert strahler.check(game, result.trees[p], p, result.regions[p],
                                      compress='--compress' in backend.options).ok
        else:
            args = _native.options(options, {})
            assert _native.call('progress_measures', game._pointer(), args, len(args)) == expected.stdout
            assert strahler.progress_measures(game, args=options) == json.loads(expected.stdout)


@pytest.mark.parametrize('args', [(), ('--tree-k=1',), ('--kary=1',),
    ('--tree-file=' + str(ROOT / 'tests/trees/one_child.tree'),),
    ('--adaptive-t',), ('--adaptive-t=incremental',), ('--adaptive-t', '--tree-k=1'),
    ('--adaptive-t', '--max-host-leaves=1'), ('--search=lexicographic',)])
@pytest.mark.parametrize('algorithm', ['lifting', 'lifting-sym'])
@pytest.mark.parametrize('iteration', [False, True])
def test_host_modes(args, algorithm, iteration):
    text = (ROOT / 'tests/games/strahler_two.pg').read_text()
    flags = [f'--algorithm={algorithm}', '--stats', *args, *(['--iter-shave'] if iteration else [])]
    expected = cli('pg2adot', ['--format=json', *flags], text)
    with strahler.Game.from_text(text) as game:
        if algorithm == 'lifting-sym' and any(a.startswith('--adaptive-t') for a in args):
            assert expected.returncode == 2
            assert 'adaptive' in expected.stderr
            for run in (strahler.decompose, strahler.trace):
                with pytest.raises(strahler.InputError, match='adaptive') as error:
                    run(game, args=flags)
                assert error.value.status == expected.returncode
            return
        result = strahler.decompose(game, args=flags)
        assert expected.returncode == 0, expected.stderr
        assert result.to_json() == expected.stdout
        reported = player_stats(expected.stderr)
        assert result.data['parameters'] == [
            {key: int(stats[key]) for key in ('H', 'K', 't', 'arity') if key in stats}
            for stats in reported]
        assert result.data['budget_exhausted'] == ('budget_exhausted=yes' in expected.stderr)
        observed = strahler.trace(game, args=flags)
        assert observed.state(-1).trees == observed.result.trees == result.trees


def test_scc_rank_uses_only_the_stalled_residual():
    # The chain removes the seven-vertex rank-three fork. The other
    # component still needs a probe, but its rank is only two.
    game = (ROOT / 'tests/games/disagree_lifting_strahler.pg').read_text().split(';', 1)[1]
    game += ('10 4 0 10,11,14;11 2 0 10,12,13;12 0 0 11,12;13 0 0 11,13;'
             '14 2 0 10,15,16;15 0 0 14,15;16 0 0 14,16;')
    run = cli('pg2adot', ['--format=stats', '--iter-shave', '--search=skip-chain-scc'], game)
    assert run.returncode == 0
    assert 'round=1 k=1 t=0 shaved=7' in run.stderr
    assert run.stderr.count('scc-rank: r=2 probe=(2,1)') == 1


@pytest.mark.parametrize('drop_round_pair', [False, True])
def test_replay_rejects_tampered_scc_probe_parameter(drop_round_pair):
    with strahler.Game.from_file(ROOT / 'tests/games/shave_strahler_three.pg') as game:
        trace = strahler.trace(game, 'lifting', search='skip-chain-scc', iter_shave=True)
        assert trace.state(-1).trees == trace.result.trees
        probe = next(e for e in trace.events if e.get('phase') == 't_raised' and e['value'] == 2)
        done = next(e for e in trace.events if e.get('round_pair') == [3, 2])
        replay = Replay()
        with pytest.raises(AssertionError, match='iteration_done'):
            for event in trace.events:
                if event is probe:
                    event = dict(event, value=1)
                elif event is done and drop_round_pair:
                    event = event.copy()
                    del event['round_pair']
                replay.apply(event)


def test_replay_rejects_missing_final_scc_iteration():
    with strahler.Game.from_file(ROOT / 'tests/games/shave_strahler_three.pg') as game:
        trace = strahler.trace(game, 'lifting', search='skip-chain-scc', iter_shave=True)
        *prefix, done, result = trace.events
        assert done['phase'] == 'iteration_done' and done['round_pair'] == [3, 2]
        assert result['event'] == 'result'
        replay = Replay()
        for event in prefix:
            replay.apply(event)
        with pytest.raises(AssertionError, match='iteration_done'):
            replay.apply(dict(result, step=done['step']))


def test_skipped_pass_trace(tmp_path):
    game = (ROOT / 'tests/games/strahler_two.pg').read_text()
    trace = tmp_path / 'shave.jsonl'

    def snapshots(*host):
        run = cli('pg2adot', ['--iter-shave', *host, f'--trace={trace}'], game)
        assert run.returncode == 0, run.stderr
        replay = Replay()
        iterations = []
        odd_pass = []
        for event in map(json.loads, trace.read_text().splitlines()):
            replay.apply(event)
            if event.get('player') == 1:
                kind = event.get('phase', event['event'])
                if kind == 'host_built':
                    odd_pass = []
                odd_pass.append(kind)
            if event.get('phase') == 'iteration_done':
                iterations.append([labels.copy() for labels in replay.labels])
        return iterations, odd_pass

    skipped, odd_pass = snapshots('--adaptive-t')
    # Both iterations use (K=1, t=0). Fixed-host shaving lifts both players.
    lifted, odd_reference = snapshots('--tree-k=1', '--tree-t=0')
    assert len(skipped) == 2 and skipped == lifted
    assert skipped[1][1] == {1: ((), 'S', 3), 2: ((), 'S', 3)}
    assert odd_pass == ['host_built', 'labels_reset', 'labels', 'labels', 'dominion_certified']
    # Even certifies the entire residual before the fixed Odd pass, so its
    # two initial TOP labels also give the final state without a lift event.
    assert odd_reference == odd_pass


def test_skipped_even_pass_trace(tmp_path):
    # Table search skips Even's second pass; replay must still put all 16
    # remaining vertices at Even's root TOP, as the lifting passes around it do.
    trace = tmp_path / 'shave.jsonl'
    run = cli('pg2adot', ['--iter-shave', '--search=table', f'--trace={trace}'],
              (ROOT / 'tests/games/shave_strahler_three.pg').read_text())
    assert run.returncode == 0, run.stderr
    replay = Replay()
    passes = {0: [], 1: []}
    rounds = []
    for event in map(json.loads, trace.read_text().splitlines()):
        replay.apply(event)
        kind = event.get('phase', event['event'])
        if event.get('player') in passes:
            if kind == 'host_built':
                passes[event['player']] = []
            passes[event['player']].append(kind)
        if kind == 'iteration_done':
            rounds.append((['lift' in passes[p] for p in (0, 1)],
                           [labels.copy() for labels in replay.labels]))
    (lifted, first), (skipped, second), (_, third) = rounds[:3]
    assert lifted == [True, True] and skipped == [False, True]
    top = ((), 'S', 4)
    assert set(first[0].values()) == {top}
    assert second[0] == third[0] == dict.fromkeys(second[1], top)
    assert len(second[0]) == 16


@pytest.mark.parametrize('algorithm', ['zielonka', 'zielonka-sym', 'lifting', 'lifting-sym'])
@pytest.mark.parametrize('compress', [False, True])
def test_every_trace_state(algorithm, compress, tmp_path):
    text = (ROOT / 'tests/games/otj22-fig1.gm').read_text()
    with strahler.Game.from_text(text) as game:
        traced = strahler.trace(game, algorithm, compress=compress)
        replay = Replay()
        snapshots = []
        for i, event in enumerate(traced.events):
            replay.apply(event)
            state = traced.state(i)
            expected = [replay.materialized(p) if event['event'] == 'result' else replay.tree(p)
                        for p in range(2)]
            assert [as_dict(tree) for tree in state.trees] == expected
            snapshots.append(state.trees)
            if event['event'] == 'check':
                candidate = state.candidate(event['player'], event['path'], event['subgame'])
                result = strahler.check(game, candidate, event['player'], event['subgame'], compress=compress)
                assert result.ok == event['is_attractor_decomposition']
        assert traced.state(-1).trees == traced.result.trees
        for i in range(len(traced) - 1, -1, -1):
            assert traced.state(i).trees == snapshots[i]
        assert all(actual.ok == event['is_attractor_decomposition']
                   for event, actual in traced.check_claims())
        assert len(list(traced.steps('call'))) == sum(e['event'] == 'call' for e in traced.events)
        assert snapshots[-1] == traced.result.trees
        with pytest.raises(IndexError):
            traced.state(len(traced))
        trace_path = tmp_path / 'trace.jsonl'
        flags = [f'--algorithm={algorithm}', *(['--compress'] if compress else [])]
        expected = cli('pg2adot', ['--format=json', *flags, f'--trace={trace_path}'], text)
        assert expected.returncode == 0, expected.stderr
        events = [json.loads(line) for line in trace_path.read_text().splitlines()]
        events[0]['options'] = traced.events[0]['options']
        assert events == list(traced.events)


@pytest.mark.parametrize('compress', [False, True])
def test_check_claims_uses_result_compression(compress):
    with strahler.Game.from_file(ROOT / 'tests/games/compress.pg') as game:
        run = strahler.trace(game, 'lifting-sym', compress=compress)
        header, *events = run.events
        options = header['options'].copy()
        if compress:
            options.remove('--compress')
        else:
            options.append('--compress')
        tampered = strahler.Trace(game, [dict(header, options=options), *events], run.result)
        claims = list(tampered.check_claims())
        assert claims
        assert all(actual.ok == event['is_attractor_decomposition'] for event, actual in claims)


@pytest.mark.parametrize('algorithm,expected', [
    ('zielonka', [10, 50, 218, 898, 3626, 14546]),
    ('zielonka-sym', [7, 23, 47, 83, 131, 191])])
def test_hk_paper_calls(algorithm, expected):
    actual = []
    for k in range(2, 13, 2):
        with strahler.Game.from_text(hk(k)) as game:
            traced = strahler.trace(game, algorithm)
            counts = Counter(e['event'] for e in traced.events)
            actual.append(counts['call'])
            assert counts['result'] == counts['header'] == 1
    assert actual == expected


def test_located_errors_and_restriction():
    with strahler.Game.from_text('0 2 0 0;1 0 0 1;2 0 0 2;3 1 1 3;') as game:
        tree = dict(h=2, H=[0], T=[], S=[], children=[
            dict(h=0, H=[1, 2], T=[], S=[], children=[])])
        valid = strahler.check(game, tree, 0, [0, 1, 2])
        assert valid.ok and valid.condition is strahler.Condition.OK
        assert valid.condition.name == 'OK' and int(valid.condition) == 0
        assert strahler.check(game, tree, 0, []).ok
        # A child with the parent's bound breaks Definition 1 at that child.
        tree['children'][0]['h'] = 2
        error = strahler.check(game, tree, 0, [0, 1, 2])
        assert not error.ok and error.condition == 8 and error.path == (0,)
        assert error.condition is strahler.Condition.CHILD
        tree['children'][0]['h'] = 0
        tree['h'] = 0
        tree['children'] = []
        tree['H'] = [0, 1, 2]
        error = strahler.check(game, tree, 0, [0, 1, 2])
        assert not error.ok and error.condition == 4 and error.vertex == 0 and error.path == ()
        assert error.condition is strahler.Condition.PRIORITY
        assert error.message
        assert strahler.check(game, None, 0, []).ok
        assert not strahler.check(game, None, 0, [0]).ok


def test_relative_parts_are_checked():
    with strahler.Game.from_text('0 0 0 0;') as game:
        escaped = r'{"\u0068":0,"H":[0],"T":[],"S":[],"children":[]}'
        assert strahler.check(game, escaped, 0).ok
        tree = dict(h=0, H=[], T=[0], S=[], children=[])
        error = strahler.check(game, tree, 0)
        assert (error.ok, error.condition, error.path, error.vertex) == (False, 5, (), 0)
        tree.update(H=[0], T=[], S=[0])
        error = strahler.check(game, tree, 0)
        assert (error.ok, error.condition, error.path, error.vertex) == (False, 10, (), 0)


def test_partial_labels():
    with strahler.Game.from_text('0 2 1 1;1 1 1 1;2 1 1 2;') as game:
        labels = dict(player=0, h=2, tree='0|1|', labels=[
            dict(vertex=1, path=[0], part='S'), dict(vertex=2, path=[1], part='S')])
        result = strahler.materialize_partial(game, labels)
        assert [(p['condition'], p['path'], p['vertex']) for p in result['problems']] == [
            (22, [0], 1), (22, [1], 2)]
        assert len(result['tree']['children']) == 2
        labels['labels'][0]['part'] = 'H'
        with pytest.raises(strahler.InputError, match='compatible'):
            strahler.materialize_partial(game, labels)


def test_game_and_generators():
    with strahler.Game.from_text('parity 99;start 42;42 12 1 99 "a";99 3 0 42;') as game:
        assert game.vertices == (42, 99)
        assert game.edges == ((42, 99), (99, 42))
        assert game.start == 42 and game.priority == {42: 12, 99: 3}
        assert game.owner == {42: 1, 99: 0}
        assert game.successors == {42: (99,), 99: (42,)}
        assert game.names == {42: 'a', 99: None}
    with pytest.raises(ValueError, match='closed'):
        strahler.decompose(game)
    project = json.loads((BUILD / 'meson-info/intro-projectinfo.json').read_text())
    assert strahler.version() == project['version']
    actual = strahler.genstree(2, 3, 1)
    expected = cli('genstree', ['--json', '--strahler=2', '--height=3', '--log-leaves=1'], '')
    assert actual == json.loads(expected.stdout)
    assert strahler.pms_tree('0|1|') == json.loads(cli('pms2dot', ['--format=json'], '0|1|').stdout)
    assert strahler.pms_tree('1|0|', reorder=True)['tree'] == strahler.pms_tree('0|1|')['tree']


def test_errors():
    for text in ('bad', '', '0 0 0 7;', '0 0 0 0;\0junk'):
        with pytest.raises(strahler.InputError):
            strahler.Game.from_text(text)
    with strahler.Game.from_text('0 0 0 0;') as game:
        for flags in (['--algorithm=bad'], ['--format=dot'], ['--trace=x'], ['--labels=sets'], ['--adaptive-t=oops']):
            with pytest.raises(strahler.InputError):
                strahler.decompose(game, args=flags)
        for tree in ('{', '{}', '{"h":0,"h":0}', '{"h":-1}', 'null trailing', 'null\0oops', '[' * 1100 + 'null' + ']' * 1100):
            with pytest.raises(ValueError):
                strahler.check(game, tree, 0)
        with pytest.raises(strahler.StrahlerError, match='limit') as error:
            strahler.trace(game, trace_limit=1)
        assert error.value.events[-1]['event'] == 'truncated'
        with pytest.raises(strahler.InputError):
            strahler.progress_measures(game, bits=3)
        with pytest.raises(ValueError):
            strahler.decompose(game, args=['--compress\0foo'])
    with pytest.raises(strahler.InputError):
        strahler.genstree(0, 1, 0)
    with pytest.raises(ValueError):
        strahler.genstree(2**32, 1, 0)
    with pytest.raises(strahler.StrahlerError):
        strahler.pms_tree('bad')


def test_concurrent_calls():
    with strahler.Game.from_file(ROOT / 'tests/games/otj22-fig1.gm') as game:
        algorithms = ['zielonka', 'zielonka-sym', 'lifting', 'lifting-sym'] * 5
        expected = {a: strahler.decompose(game, a).to_json() for a in set(algorithms)}
        with ThreadPoolExecutor(max_workers=4) as pool:
            actual = list(pool.map(lambda a: strahler.decompose(game, a).to_json(), algorithms))
        assert actual == [expected[a] for a in algorithms]
        assert game.priority[2] == 5


def test_repeated_calls_rss():
    statm = Path('/proc/self/statm')
    if not statm.exists():
        pytest.skip('Linux RSS check; native ownership also runs under sanitizers')

    def batch(count):
        for _ in range(count):
            with strahler.Game.from_text('0 2 0 0;1 1 1 1;') as game:
                result = strahler.decompose(game, 'zielonka')
                assert strahler.check(game, result.trees[0], 0, result.regions[0]).ok
                assert strahler.trace(game, 'zielonka-sym').state(-1).trees
                strahler.progress_measures(game)
                strahler.genstree(1, 2, 0)
                strahler.pms_tree('0|1|')
    batch(100)
    before = int(statm.read_text().split()[1]) * os.sysconf('SC_PAGE_SIZE')
    batch(1000)
    after = int(statm.read_text().split()[1]) * os.sysconf('SC_PAGE_SIZE')
    assert after - before < 8 * 1024 * 1024, (before, after)


def test_versioned_library_loader(tmp_path):
    source = Path(_native.library()._name).resolve()
    shutil.copyfile(source, tmp_path / source.name)
    for override in ('.', source.name):
        env = dict(os.environ, STRAHLER_LIB=override)
        completed = subprocess.run([sys.executable, '-c',
            'import strahler; assert strahler.version()'], env=env, cwd=tmp_path,
            capture_output=True, text=True, timeout=10)
        assert completed.returncode == 0, completed.stderr


@pytest.mark.parametrize('abi', [None, 0, 2])
def test_import_requires_search_opt_outs(abi, monkeypatch):
    lib = SimpleNamespace(strahler_version=Mock(return_value=b'0.4.2.dev182+g7c43e20'))
    if abi is not None:
        lib.strahler_abi_version = Mock(return_value=abi)
    monkeypatch.setattr(_native, '_library', None)
    monkeypatch.setattr(_native.C, 'CDLL', lambda path: lib)
    with pytest.raises(ImportError, match='ABI 1.*--no-iter-shave.*--no-prefix-floors'):
        reload(strahler)
    assert _native._library is None


def test_missing_abi_symbol_rejected(monkeypatch):
    lib = SimpleNamespace(strahler_abi_version=Mock(return_value=1),
                          strahler_version=Mock(return_value=b'0.4.2.dev181'))
    monkeypatch.setattr(_native, '_library', None)
    monkeypatch.setattr(_native.C, 'CDLL', lambda path: lib)
    with pytest.raises(ImportError, match='missing.*strahler_game_parse'):
        _native.library()
    assert _native._library is None


def test_split_wheel_library_lookup(tmp_path, monkeypatch):
    source = Path(_native.library()._name).resolve()
    directory = tmp_path / 'platlib' / '.strahler.mesonpy.libs'
    directory.mkdir(parents=True)
    target = directory / source.name
    shutil.copyfile(source, target)
    monkeypatch.delenv('STRAHLER_LIB', raising=False)
    monkeypatch.setattr(_native, '__file__', str(tmp_path / 'purelib/strahler/_native.py'))
    monkeypatch.setattr(_native.sysconfig, 'get_path', lambda name: str(directory.parent))
    monkeypatch.setattr(_native, '_library', None)
    assert Path(_native.library()._name) == target


@pytest.mark.parametrize('options', [dict(player='even'), dict(player='odd'),
    dict(args=['--player=even']), dict(args=['--player=odd'])])
def test_trace_requires_both_players(options):
    with strahler.Game.from_text('0 0 0 0;1 1 1 1;') as game:
        with pytest.raises(ValueError, match='both'):
            strahler.trace(game, 'zielonka', **options)
        for both in ({}, dict(player='both'), dict(args=['--player=both'])):
            run = strahler.trace(game, 'zielonka', **both)
            assert all(tree is not None for tree in run.result.trees)
            assert run.state(-1).trees == run.result.trees


@pytest.fixture
def deep_zielonka():
    text = even_self_loops(600)
    with strahler.Game.from_text(text) as game:
        yield text, game, strahler.decompose(game, 'zielonka')


@pytest.fixture
def deep_zielonka_trace(deep_zielonka):
    _, game, result = deep_zielonka
    # Replay the final set updates without retaining repeated intermediate subtrees.
    events = [dict(event='header', schema='strahler-trace/1', algorithm='zielonka')]
    for depth, v in enumerate(reversed(game.vertices)):
        for part in 'HTS':
            events.append(dict(event='set', step=len(events), player=0, h=2 * v, path=[0] * depth,
                               children=int(v > 0), part=part, vertices=[v] if part == 'H' else []))
    events.append(dict(event='result', step=len(events), result=result.data))
    return strahler.Trace(game, events, result)


def test_deep_zielonka_witness_round_trip(deep_zielonka, deep_zielonka_trace, tmp_path):
    from trace_replay import check_input
    text, game, result = deep_zielonka
    n = len(game.vertices)
    output = cli('pg2adot', ['--format=json', '--algorithm=zielonka'], text)
    assert output.returncode == 0, output.stderr
    assert result.to_json() == output.stdout
    node, other = result.trees
    assert other is None and result.regions[0] == frozenset(range(n))
    for v in reversed(range(n)):
        assert node.h == 2 * v and node.H == {v}
        if v:
            node, = node.children
    assert not node.children and node.path == (0,) * (n - 1)
    assert strahler.check(game, result.trees[0], 0).ok
    assert strahler.check(game, result.data['trees'][0], 0).ok
    run = deep_zielonka_trace
    state = run.state(-1)
    assert state.trees == result.trees and state.materialized(0) == state.candidate(0)
    assert run.state(-2).trees == state.trees

    pg = tmp_path / 'deep.pg'
    pg.write_text(text)
    encoded = check_input(dict(player=0, subgame=game.vertices), state.trees[0].to_dict())
    assert subprocess.run([BUILD / 'trace_check', pg, '0'], input=encoded, text=True,
                          capture_output=True, check=True).stdout == '1 0\n'

    tree = result.trees[0].to_dict()
    leaf = tree
    while leaf['children']:
        leaf, = leaf['children']
    leaf['T'], leaf['H'] = leaf['H'], []
    rejected = strahler.check(game, tree, 0)
    assert not rejected.ok and rejected.condition == strahler.Condition.TOP
    assert rejected.path == node.path == rejected.violations[0].path


def test_deep_label_replay(deep_zielonka):
    from strahler._widget_state import TraceCursor
    _, game, result = deep_zielonka
    events = [dict(event='header', schema='strahler-trace/1', algorithm='lifting'),
              dict(event='phase', step=1, phase='labels_reset', player=0)]
    for depth, v in enumerate(reversed(game.vertices)):
        events.append(dict(event='labels', step=len(events), player=0, vertex=v,
                           path=[0] * depth, part='H', h=2 * v))
    run = strahler.Trace(game, events, result)
    cursor = TraceCursor(run)
    state = cursor.seek(-1)
    assert state.trees == result.trees and state.materialized(0) == state.candidate(0)
    candidate, domain, problems = cursor.candidate(0)
    assert candidate == result.trees[0] and domain == list(game.vertices) and not problems

    events.append(dict(event='phase', phase='shave_applied', step=len(events), result=result.data))
    shaved = strahler.Trace(game, events, result).state(-1)
    assert strahler.Node.from_dict(shaved.shaves[0][0]) == candidate


def test_deep_notebook_witness(deep_zielonka, monkeypatch):
    from runpy import run_path
    monkeypatch.syspath_prepend(str(ROOT / 'jupyter-examples'))
    from family_benchmarks import shape_html, small_shape
    from lexicographic_nester import label_priorities, tree_strahler, tree_vertices
    text, game, result = deep_zielonka
    tree, _ = result.data['trees']
    n = len(game.vertices)
    with pytest.raises(ValueError, match='more than 64'):
        small_shape(tree)
    shape = small_shape(tree, [n])
    assert shape_html([shape, None]).count('H=1, T=0, S=0') == n
    labeled = label_priorities(tree)
    for _ in range(n - 1):
        labeled, = labeled['children']
    assert labeled['label'] == 'ε' + '1' * (n - 1) + ': bound 0'
    pm = strahler.progress_measures(game, k=1, t=0)['rounds'][-1]['trees'][0]['tree']
    assert tree_strahler(pm) == 1 and tree_vertices(pm) == set(game.vertices)
    count_run = run_path(str(ROOT / 'jupyter-examples/otj22.py'))['count_run']
    _, report, _ = count_run(text, 'lifting', kary=1, iter_shave=False)
    assert strahler.Node.from_dict(report['trees'][0]) == result.trees[0]


def test_deep_witness_widget(deep_zielonka):
    pytest.importorskip('anywidget')
    from strahler.widgets import TreeView
    _, game, result = deep_zielonka
    view = TreeView(result.trees[0], aggregate=True)
    try:
        assert view.data['vertices'] == list(game.vertices)
        for mode in ('squares', 'tree'):
            view.mode = mode
            assert view._static_svg().count('data-node-outline=') == len(game.vertices)
    finally:
        view.close()


def test_deep_stepper_event(deep_zielonka_trace):
    pytest.importorskip('anywidget')
    from strahler.widgets import Stepper
    stepper = Stepper(deep_zielonka_trace)
    stepper.end()
    controls = stepper.controls.get_state()['data']
    assert controls['event'] == dict(event='result', step=stepper.index)
    summary = controls['event_summary']
    assert 'witness node count 600' in summary and len(summary) < 100
    assert summary in stepper._repr_mimebundle_()['text/html']
    assert stepper.state.event['result'] is deep_zielonka_trace.result.data


def test_deep_prefix_rejected_without_crashing():
    completed = subprocess.run([sys.executable, '-c', '''
import resource
import strahler
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
soft, hard = resource.getrlimit(resource.RLIMIT_STACK)
try:
    resource.setrlimit(resource.RLIMIT_STACK, (min(8 * 1024 * 1024, hard) if hard >= 0 else 8 * 1024 * 1024, hard))
except ValueError:
    # macOS rejects re-setting an unlimited hard stack limit; its default soft limit is 8 MiB.
    assert 0 <= soft <= 8 * 1024 * 1024, soft
try:
    strahler.pms_tree('e,' * 150000 + 'e|')
except strahler.InputError as error:
    assert error.status == 2 and 'depth' in str(error)
else:
    raise AssertionError('deep prefix accepted')
with strahler.Game.from_text('0 0 0 0;') as game:
    labels = dict(player=0, h=0, tree='e,' * 150000 + 'e|', labels=[])
    try:
        strahler.materialize_partial(game, labels)
    except strahler.InputError:
        pass
    else:
        raise AssertionError('deep label host accepted')
'''], capture_output=True, text=True, timeout=15)
    assert completed.returncode == 0, (completed.returncode, completed.stderr)


def test_all_violations_keep_first_failure_and_external_edges():
    with strahler.Game.from_text('10 2 0 10;20 0 1 30;30 0 0 30;40 0 0 30;') as game:
        child = lambda vertices: dict(h=0, H=vertices, T=[], S=[], children=[])
        tree = dict(h=2, H=[10], T=[], S=[], children=[child([20]), child([30])])
        result = strahler.check(game, tree, 0)
        assert (result.condition, result.path, result.vertex) == (strahler.Condition.TRAP, (0,), 20)
        assert result.violations == (
            strahler.Violation(strahler.Condition.TRAP, (0,), 20, (20, 30)),
            strahler.Violation(strahler.Condition.ATTRACTOR, (1,), 40, (40, 30)))
        tree['children'][0]['H'] = []
        # The first child is pruned; the later failure keeps its original index.
        restricted = strahler.check(game, tree, 0, [10, 30, 40])
        assert restricted.path == restricted.violations[0].path == (1,)
        tree['children'][1]['S'] = [40]
        assert strahler.check(game, tree, 0, [10, 30, 40]).violations == ()
