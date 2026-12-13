"""Check saved outputs and execute copies with this interpreter's kernel."""

import json
import os
from pathlib import Path
import re
import sys
from time import perf_counter

import pytest

EXAMPLES = Path(__file__).resolve().parents[1] / 'jupyter-examples'
NOTEBOOKS = sorted(EXAMPLES.glob('*.ipynb'))


@pytest.fixture(autouse=True)
def examples_path(monkeypatch):
    monkeypatch.syspath_prepend(str(EXAMPLES))


@pytest.fixture
def executor():
    import importlib.util
    pytest.importorskip('nbclient')
    pytest.importorskip('anywidget')
    spec = importlib.util.spec_from_file_location('execute_notebooks',
                EXAMPLES.parent / 'scripts/execute_notebooks.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_save_is_deterministic_without_a_kernel(executor, tmp_path, monkeypatch):
    import nbformat
    import strahler
    from ipywidgets import VBox, Output, IntSlider, Textarea
    from strahler.widgets import Stepper

    path = tmp_path / 'example.ipynb'
    notebook = nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell('example()')])
    notebook.metadata.widgets = {'stale': 'state'}
    notebook.cells[0].metadata.execution = {'old': 'timing'}
    nbformat.write(notebook, path)
    kernels = tmp_path / 'kernels'
    spec = kernels / 'strahler-examples'
    spec.mkdir(parents=True)
    argv = [sys.executable, '-m', 'ipykernel_launcher', '-f', '{connection_file}']
    (spec / 'kernel.json').write_text(json.dumps(dict(argv=argv, display_name='test', language='python')))
    model_ids = []

    class Client:
        def __init__(self, notebook, **kwargs):
            self.notebook = notebook
            assert kwargs['timeout'] == 60 and kwargs['record_timing'] is False
            assert kwargs['allow_errors'] is False
            assert kwargs['resources']['metadata']['path'] == str(tmp_path)
            assert kwargs['km'].kernel_spec.argv == argv

        def execute(self, **kwargs):
            assert kwargs['cleanup_kc'] is True and kwargs['env']['PATH'] == os.environ['PATH']
            with strahler.Game.from_text('0 2 0 0,1 "<a&b>"; 1 1 1 1;') as game:
                stepper = Stepper(strahler.trace(game, 'zielonka-sym'))
                stepper.next('check')
                captured = Output(outputs=[nbformat.v4.new_output('stream', name='stdout', text='<captured>')])
                panel = VBox([stepper, stepper.call_tree(), captured,
                              IntSlider(value=4, description='k'), Textarea(value='<input>')])
                self.widget_state = {}
                def collect(widget):
                    self.widget_state[widget.model_id] = widget.get_state()
                    for child in getattr(widget, 'children', ()):
                        collect(child)
                collect(panel)
                model_ids.append(panel.model_id)
                self.notebook.cells[0].execution_count = 1
                self.notebook.cells[0].outputs = [nbformat.v4.new_output(
                    'display_data', data=panel._repr_mimebundle_())]

    monkeypatch.setattr(executor, 'NotebookClient', Client)
    executor.execute_notebook(path, kernels)
    first = path.read_bytes()
    saved = nbformat.read(path, as_version=4)
    assert 'widgets' not in saved.metadata and 'execution' not in saved.cells[0].metadata
    assert saved.cells[0].execution_count == 1
    data = saved.cells[0].outputs[0].data
    assert executor.WIDGET_MIME not in data
    html = data['text/html']
    assert html.count('<svg') == 4
    for text in ('&lt;a&amp;b&gt;', '&lt;captured&gt;', 'k: 4', '&lt;input&gt;', 'algorithm claim:', 'Independent:'):
        assert text in html
    executor.execute_notebook(path, kernels)
    assert model_ids[0] != model_ids[1]
    assert first == path.read_bytes()
    assert not path.with_suffix('.ipynb.tmp').exists()

    def fail(*args, **kwargs):
        raise RuntimeError('execution failed')
    monkeypatch.setattr(Client, 'execute', fail)
    with pytest.raises(RuntimeError, match='execution failed'):
        executor.execute_notebook(path, kernels)
    assert first == path.read_bytes()


def test_freeze_rejects_errors_and_volatile_output(executor):
    import nbformat
    error = nbformat.v4.new_output('error', ename='ValueError', evalue='bad input', traceback=[])
    notebook = nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell('')])
    notebook.cells[0].outputs = [error]
    with pytest.raises(ValueError, match='Notebook error'):
        executor.freeze_outputs(notebook, {})
    notebook.cells[0].outputs = []
    with pytest.raises(ValueError, match='Notebook error'):
        executor.freeze_outputs(notebook, {'output-widget': {'outputs': [error]}})
    for text in ('/home/someone/build', '<Game at 0x12345678>'):
        notebook.cells[0].outputs = [nbformat.v4.new_output('stream', name='stdout', text=text)]
        with pytest.raises(ValueError, match='Volatile output'):
            executor.freeze_outputs(notebook, {})


def test_notebook_index_and_version_mismatch(monkeypatch, capsys):
    index = (EXAMPLES / 'README.md').read_text()
    assert re.findall(r'^\| \[.*?\]\(([^()]+\.ipynb)\)', index, re.M) == [p.name for p in NOTEBOOKS]
    assert len(NOTEBOOKS) == 13
    import importlib.metadata
    from types import SimpleNamespace
    monkeypatch.setitem(sys.modules, 'strahler', SimpleNamespace(version=lambda: '0.0.1'))
    monkeypatch.setattr(importlib.metadata, 'version', lambda name: '0.0.2')
    setup = ''.join(json.loads(NOTEBOOKS[0].read_text())['cells'][0]['source'])
    with pytest.raises(RuntimeError, match='version mismatch'):
        exec(compile(setup, str(NOTEBOOKS[0]), 'exec'), {})
    assert not capsys.readouterr().out


def test_repeated_ad_shaving_pair(monkeypatch):
    monkeypatch.syspath_prepend(str(EXAMPLES.parent / 'scripts'))
    from kt_heatmap import stats_summary
    stats = EXAMPLES.parent / 'decomp/FairSchedulern=2_compact/lifting-adaptive+iter.stats'
    row = stats_summary('lifting-adaptive+iter', stats, 'complete', 5596)
    assert row['pairs_used'] == [(1, 0), (2, 1)]
    assert row['final_pair'] == [2, 1]
    assert row['won'] == [5596, 0]


def test_kt_heatmap_smoke_recordings():
    from kt_maps import histogram, read_recording, summary
    data = EXAMPLES / 'data/kt-heatmap'
    for dataset, games in [('keiren', 5), ('syntcomp', 6)]:
        header, runs = read_recording(data / f'smoke-{dataset}.jsonl', dataset)
        assert header['seconds'] == 5 and header['jobs'] == 1 and header['schema'] == 2
        assert all('--format=stats' in flags for flags in header['commands'].values())
        for rows in runs.values():
            assert len(rows) == games
            assert summary(rows) == [games, 5, games - 5, 0, 0, 0]
            assert histogram(rows, rows).total() == 5
            for row in rows.values():
                if row['outcome'] == 'complete':
                    assert row['reference_agrees'] and sum(row['won']) == row['vertices']
                    assert row['parameters'].keys() == {'even', 'odd'}
                    if row['backend'].endswith('+iter'):
                        assert row['final_pair'] in row['pairs_used']
    unsupported = runs['lifting']['parity/aut1.ehoa']
    assert unsupported['outcome'] == 'unsupported acceptance' and unsupported['seconds'] is None
    button = runs['pm-strahler-adaptive+iter']['parity/Button.tlsf.ehoa']
    assert button['pairs_used'] == [[1, 0], [1, 1], [1, 2], [2, 0], [2, 1]]
    assert button['final_pair'] == [2, 1]


def test_kt_heatmap_empty_and_missing_journals(tmp_path, monkeypatch, capsys):
    import kt_maps

    data = tmp_path / 'data/kt-heatmap'
    data.mkdir(parents=True)
    (data / 'keiren.jsonl').touch()
    (data / 'keiren-skip-chain-tab.jsonl').touch()
    monkeypatch.chdir(tmp_path)
    doc = json.loads((EXAMPLES / '12-kt-heatmap.ipynb').read_bytes())
    namespace = dict(vars(kt_maps), Path=Path, display=print, Markdown=str)
    for cell in doc['cells']:
        if cell['cell_type'] == 'code' and cell['id'] != 'package-check':
            exec(''.join(cell['source']), namespace)
    output = capsys.readouterr().out.lower()
    assert 'keiren.jsonl: no data yet' in output
    assert 'syntcomp.jsonl: no data yet' in output
    assert namespace['recordings'] == {}
    assert 'keiren-extra.jsonl: no data yet' in output
    assert 'syntcomp-extra.jsonl: no data yet' in output
    assert namespace['extra_recordings'] == {}
    assert 'keiren-skip-chain-tab.jsonl: no data yet' in output
    assert 'syntcomp-skip-chain-tab.jsonl: no data yet' in output
    assert namespace['tab_recordings'] == {}
    assert 'keiren-sym-skip-chain-scc.jsonl: no data yet' in output
    assert 'syntcomp-sym-skip-chain-scc.jsonl: no data yet' in output
    assert namespace['sym_scc_recordings'] == {}


def test_kt_heatmap_zielonka_timings(tmp_path, monkeypatch):
    import kt_maps

    data = tmp_path / 'data/kt-heatmap'
    data.mkdir(parents=True)
    header = dict(schema=2, set='keiren', jobs=1, seconds=5, memory_bytes=2 << 30,
                  commands={b: ['pg2adot', '--algorithm=' + b, '--format=stats'] for b in kt_maps.ZIELONKA})
    header['commands']['pm-strahler'] = ['pg2pmdot', '--algorithm=strahler', '--format=stats']
    journal = [header]
    for game, winner in [('agrees', 'even'), ('disagrees', 'odd')]:
        common = dict(game=game, attempt=1, pg_sha256='a' * 64)
        journal.append(dict(common, type='game', vertices=2, preparation='ready', reference={'start_winner': 'even'}))
        solved = dict(common, outcome='complete', seconds=0.1, start_winner=winner, won=[1, 1])
        for backend in kt_maps.ZIELONKA:
            journal.append(dict(solved, backend=backend, final_pair=None))
        if game == 'agrees':
            side = dict(k=1, t=1, depth=1)
            journal.append(dict(solved, backend='pm-strahler', parameters=dict(even=side, odd=side),
                                pairs_used=None, final_pair=[1, 1]))
    (data / 'keiren.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in journal))
    monkeypatch.chdir(tmp_path)
    tables, displays = {}, []

    def table(headers, rows):
        tables[headers[0], headers[1]] = {row[0]: dict(zip(headers, row, strict=True)) for row in rows}

    namespace = dict(vars(kt_maps), Path=Path, display=displays.append, Markdown=str, HTML=str, table=table,
                     release_games=lambda _: {'agrees', 'disagrees'})
    doc = json.loads((EXAMPLES / '12-kt-heatmap.ipynb').read_bytes())
    for cell in doc['cells']:
        if cell['id'] in ('coverage', 'maps'):
            exec(''.join(cell['source']), namespace)
    maps = ''.join(displays)
    assert 'PM · search endpoint' in maps and 'Excluded completions' not in maps
    for label in ('Zielonka', 'Symmetric Zielonka'):
        row = tables['Backend', 'Recorded'][label]
        assert (row['Recorded'], row['Solved'], row['Failed']) == (2, 1, 0)
        assert tables['Backend', 'Contradictory complete'][label]['Contradictory complete'] == 1
        assert label not in maps and label not in tables['Visited hosts on completed games', 'Max k visited']


def saved_html(cell):
    from xml.etree import ElementTree
    return [ElementTree.fromstring(''.join(html)) for out in cell['outputs']
            if (html := out.get('data', {}).get('text/html'))]


def nonzero_endpoints(grid):
    ts = [int(th.text) for th in grid.findall('thead/tr/th')[1:]]
    return {(int(tr[0].text), t): int(td.text) for tr in grid.findall('tbody/tr')
            for t, td in zip(ts, tr[1:], strict=True) if int(td.text)}


def check_endpoint_map(backend, rows, grid):
    from collections import Counter
    from kt_maps import ITERATIVE, LABELS

    qualifier = ' (derived k)' if backend in ('lifting-adaptive', ITERATIVE[0]) else ''
    assert grid.findtext('caption') == f'{LABELS[backend]}{qualifier} · search endpoint'
    counts = nonzero_endpoints(grid)
    eligible = Counter(tuple(r['final_pair']) for r in rows.values()
                       if r['outcome'] == 'complete' and r['winner_check'] != 'contradiction')
    assert counts == eligible
    margin = {tr[0].text: int(tr[1].text) for tr in grid.findall('tfoot/tr')}
    assert margin['Timeout'] == sum(r['outcome'] == 'timeout' for r in rows.values())
    assert margin['Other unsolved'] == sum(r['outcome'] not in ('complete', 'timeout') for r in rows.values())
    assert sum(counts.values()) + sum(margin.values()) == len(rows)
    return eligible


def test_kt_heatmap_saved_counts_match_full_journals():
    from collections import Counter
    from kt_maps import BACKENDS, EXTRA, ITERATIVE, LABELS, SETS, read_recording, release_games

    doc = json.loads((EXAMPLES / '12-kt-heatmap.ipynb').read_bytes())
    cells = {c['id']: c for c in doc['cells']}
    panels = saved_html(cells['maps'])
    count_maps = [p.findall('table') for p in panels if p.tag == 'div']
    extra_maps = [p.findall('table') for p in saved_html(cells['extra-maps'])]
    deltas = iter(p for p in saved_html(cells['shaving-results']) if p.find('caption') is not None)
    cap_tables = [p for p in panels if p.findtext('thead/tr/th') == 'Plain AD universal host cap k']
    visits = [p for p in panels if p.findtext('thead/tr/th') == 'Visited hosts on completed games']
    expected_visits = {'keiren': [(6, 23), (4, 9), (2, 2), (3, 21)],
                       'syntcomp': [(5, 13), (4, 7), (3, 3), (2, 20)]}
    for dataset, tables, extra_tables, caps, visited in zip(SETS, count_maps, extra_maps, cap_tables, visits, strict=True):
        assert [(row[0].text, int(row[1].text), int(row[2].text)) for row in visited.findall('tbody/tr')] == [
            (LABELS[b], *pair) for b, pair in zip(BACKENDS, expected_visits[dataset], strict=True)]
        data = EXAMPLES / 'data/kt-heatmap'
        catalog = release_games(dataset)
        _, runs = read_recording(data / f'{dataset}.jsonl', dataset, strict=True, catalog=catalog)
        _, extra = read_recording(data / f'{dataset}-extra.jsonl', dataset, strict=True, catalog=catalog, backends=EXTRA)
        universal = runs.pop('lifting')
        assert {int(k.text): int(n.text) for k, n in caps.findall('tbody/tr')} == Counter(
            r['final_pair'][0] for r in universal.values()
            if r['outcome'] == 'complete' and r['winner_check'] != 'contradiction')
        runs.update(extra)
        for (backend, rows), grid in zip(runs.items(), tables + extra_tables, strict=True):
            check_endpoint_map(backend, rows, grid)
        for plain, shaved in [('lifting-adaptive', ITERATIVE[0]),
                              ('lifting-sym-lexicographic', 'lifting-sym-lexicographic+iter')]:
            delta = Counter()
            shared = 0
            for game in catalog:
                a, b = runs[plain][game], runs[shaved][game]
                if all(r['outcome'] == 'complete' and r['winner_check'] != 'contradiction' for r in (a, b)):
                    shared += 1
                    delta[tuple(b['final_pair'])] += 1
                    delta[tuple(a['final_pair'])] -= 1
            grid = next(deltas)
            assert grid.findtext('caption') == f'{LABELS[shaved]} minus {LABELS[plain]} ({shared} shared solves) · search endpoint'
            assert nonzero_endpoints(grid) == {pair: n for pair, n in delta.items() if n}
    assert next(deltas, None) is None


def test_kt_heatmap_saved_skip_chain_tab_matches_journals():
    from kt_maps import ITERATIVE, LABELS, SETS, read_recording, release_games

    doc = json.loads((EXAMPLES / '12-kt-heatmap.ipynb').read_bytes())
    cell = next(c for c in doc['cells'] if c['id'] == 'skip-chain-tab-results')
    panels = iter(saved_html(cell))
    data = EXAMPLES / 'data/kt-heatmap'
    backends = ('lifting-skip-chain-tab+iter', 'pm-strahler-skip-chain-tab+iter')
    for dataset in SETS:
        catalog = release_games(dataset)
        _, main = read_recording(data / f'{dataset}.jsonl', dataset, strict=True, catalog=catalog, backends=ITERATIVE)
        _, tab = read_recording(data / f'{dataset}-skip-chain-tab.jsonl', dataset, strict=True,
                                catalog=catalog, backends=backends)
        counts = {}
        for backend, grid in zip(backends, next(panels).findall('table'), strict=True):
            rows = tab[backend]
            assert rows.keys() == catalog
            assert all(row.get('winner_check') != 'contradiction' for row in rows.values())
            counts[backend] = check_endpoint_map(backend, rows, grid)

        ad, pm = backends
        signed = next(panels)
        assert signed.findtext('caption') == (
            f'{LABELS[ad]} minus {LABELS[pm]} ({len(catalog)} shared games) · search endpoint')
        delta = counts[ad].copy()
        delta.subtract(counts[pm])
        assert nonzero_endpoints(signed) == {pair: n for pair, n in delta.items() if n}

        comparison = next(panels)
        assert [th.text for th in comparison.findall('thead/tr/th')] == [
            'Solver', 'Adaptive + iter solved (main)', 'Skip-chain-tab + iter solved']
        assert [(tr[0].text, int(tr[1].text), int(tr[2].text)) for tr in comparison.findall('tbody/tr')] == [
            (solver, sum(r['outcome'] == 'complete' and r['winner_check'] != 'contradiction'
                         for r in main[a].values()), counts[b].total())
            for solver, a, b in zip(('AD', 'PM'), ITERATIVE, backends, strict=True)]
    assert next(panels, None) is None


def test_kt_heatmap_empty_pass_skip_journals():
    from kt_maps import SETS, campaign_status, read_recording, release_games

    doc = json.loads((EXAMPLES / '12-kt-heatmap.ipynb').read_bytes())
    table, = saved_html(next(c for c in doc['cells'] if c['id'] == 'empty-pass-results'))
    assert [[td.text for td in tr] for tr in table.findall('tbody/tr')] == [
        ['Keiren', 'AD', '0', '3', '0', '864', '905.7', '806.5', '0.890', '0.999'],
        ['Keiren', 'PM', '0', '0', '0', '981', '740.1', '714.9', '0.966', '1.000'],
        ['SYNTCOMP 2026', 'AD', '0', '3', '0', '365', '601.1', '439.8', '0.732', '0.999'],
        ['SYNTCOMP 2026', 'PM', '0', '8', '0', '444', '1,174.0', '862.8', '0.735', '0.999'],
    ]
    for dataset in SETS:
        catalog = release_games(dataset)
        path = EXAMPLES / 'data/kt-heatmap' / f'{dataset}-skip-chain-tab-p2.jsonl'
        header, runs = read_recording(path, dataset, strict=True, catalog=catalog,
                                      backends=('lifting-skip-chain-tab+iter', 'pm-strahler-skip-chain-tab+iter'))
        assert campaign_status(dataset, catalog, header['attempted_games'], runs)[0]
        assert all(r.get('winner_check') != 'contradiction' for rows in runs.values() for r in rows.values())


def test_kt_heatmap_saved_sym_scc_matches_journals():
    from kt_maps import LABELS, SETS, read_campaign, read_recording, release_games

    doc = json.loads((EXAMPLES / '12-kt-heatmap.ipynb').read_bytes())
    panels = iter(saved_html(next(c for c in doc['cells'] if c['id'] == 'sym-scc-results')))
    data = EXAMPLES / 'data/kt-heatmap'
    backends = ('lifting-sym-skip-chain-tab+iter', 'lifting-skip-chain-scc+iter')
    solved = {'keiren': (970, 950), 'syntcomp': (394, 401)}
    ad = 'lifting-skip-chain-tab+iter'
    for dataset in SETS:
        catalog = release_games(dataset)
        path = data / f'{dataset}-sym-skip-chain-scc.jsonl'
        header, runs = read_campaign(path, dataset, strict=True, catalog=catalog, backends=backends)
        _, original = read_recording(path, dataset, strict=True, catalog=catalog, backends=backends)
        _, deep = read_recording(path.with_stem(path.stem + '-deep'), dataset, strict=True,
                                 catalog=catalog, backends=backends)
        assert header['attempted_games'] == len(catalog)
        _, baseline = read_recording(data / f'{dataset}-skip-chain-tab.jsonl', dataset, strict=True,
                                     catalog=catalog, backends=(ad,))
        maps, comparison = next(panels).findall('table'), next(panels).findall('tbody/tr')
        for backend, grid, tr, expected in zip(backends, maps, comparison, solved[dataset], strict=True):
            rows = runs[backend]
            assert rows.keys() == catalog
            assert deep[backend].keys() == {g for g, row in original[backend].items()
                                            if row['outcome'] == 'priority depth limit'}
            assert rows == original[backend] | deep[backend]
            assert all(row['outcome'] != 'priority depth limit' for row in rows.values())
            assert all(r.get('winner_check') != 'contradiction' for r in rows.values())
            assert check_endpoint_map(backend, rows, grid).total() == expected
            shared = [g for g in catalog if rows[g]['outcome'] == baseline[ad][g]['outcome'] == 'complete'
                      and baseline[ad][g]['winner_check'] != 'contradiction']
            same = sum(rows[g]['final_pair'] == baseline[ad][g]['final_pair'] for g in shared)
            assert [td.text for td in tr] == [LABELS[backend], str(len(shared)), str(same), str(len(shared) - same)]
    assert next(panels, None) is None


def test_kt_heatmap_head_to_head_solved_counts():
    from kt_maps import LABELS, SETS, ZIELONKA, outcomes, read_recording, release_games

    doc = json.loads((EXAMPLES / '12-kt-heatmap.ipynb').read_bytes())
    cell = next(c for c in doc['cells'] if c['id'] == 'zielonka-comparison')
    totals = [t for t in saved_html(cell) if t.findtext('thead/tr/th') == 'Backend']
    backends = ('pm-strahler-skip-chain-tab+iter', 'lifting-skip-chain-scc+iter',
                'lifting-sym-skip-chain-tab+iter', *ZIELONKA)
    expected = {'keiren': (981, 950, 970, 985, 986), 'syntcomp': (452, 401, 394, 384, 389)}
    for dataset, table in zip(SETS, totals, strict=True):
        assert [(tr[0].text, int(tr[1].text)) for tr in table.findall('tbody/tr')] == [
            (LABELS[b], n) for b, n in zip(backends, expected[dataset], strict=True)]
        catalog = release_games(dataset)
        path = EXAMPLES / 'data/kt-heatmap' / f'{dataset}-zielonka.jsonl'
        _, runs = read_recording(path, dataset, strict=True, catalog=catalog, backends=ZIELONKA)
        for b, n in zip(ZIELONKA, expected[dataset][-2:], strict=True):
            assert runs[b].keys() == catalog and outcomes(runs[b], len(catalog))['Solved'] == n


def test_saved_compact_nester8_probes_match_recording():
    rows = []
    for name in ('fixed-ad-sym-compact-n8-3600s.json', 'fixed-ad-sym-compact-n8-5-4-6gib-3600s.json'):
        recording = json.loads((EXAMPLES / 'nester' / name).read_bytes())
        rows += recording['fixed_rows']
    game = recording['game']
    notebook = json.loads((EXAMPLES / '08-lexicographic-adaptive-nester.ipynb').read_bytes())
    cell = next(c for c in notebook['cells'] if c['id'] == 'fixed-ad-results')
    table, = saved_html(cell)
    saved = {(tr[2].text, tr[3].text, int(tr[5].text)): tr
             for tr in table.findall('tbody/tr') if tr[0].text == game['id']}
    assert len(saved) == len(rows)
    for row in rows:
        tr = saved[f"fixed {(row['k'], row['t'])}", row['backend'], row['memory_gib']]
        assert tr[1].text == f"{game['vertices']:,}"
        assert tr[6].text == (f"{row['seconds']:.1f}" if 'seconds' in row else '—')
        if row['outcome'] == 'memory (preflight)':
            assert tr[4].text.startswith('not run')
        else:
            assert tr[4].text == row['outcome']


def test_saved_compact_nester_pm_search_matches_recordings():
    notebook = json.loads((EXAMPLES / '08-lexicographic-adaptive-nester.ipynb').read_bytes())
    table, = saved_html(next(c for c in notebook['cells'] if c['id'] == 'compact-pm-search-results'))
    for n, tr in zip((7, 8), table.findall('tbody/tr'), strict=True):
        path = EXAMPLES / 'nester' / f'pm-iter-skip-chain-tab-compact-n{n}-3600s.json'
        row, = json.loads(path.read_bytes())['rows']
        assert [td.text for td in tr] == [
            row['game'], row['backend'], row['order'], row['outcome'], f"{row['seconds']:.1f}",
            str(tuple(row['final_pair'])) if 'final_pair' in row else '—',
            str(row.get('rounds', '—')), str(row.get('peak_rss_mib', '—')), str(row['memory_gib'])]


def test_saved_nester_skip_chain_results():
    from kt_maps import LABELS, read_campaign, release_games

    doc = json.loads((EXAMPLES / '08-lexicographic-adaptive-nester.ipynb').read_bytes())
    table, = saved_html(next(c for c in doc['cells'] if c['id'] == 'skip-chain-nester-results'))
    backends = ('lifting-sym-skip-chain-tab+iter', 'lifting-skip-chain-scc+iter')
    catalog = release_games('keiren')
    _, runs = read_campaign(EXAMPLES / 'data/kt-heatmap/keiren-sym-skip-chain-scc.jsonl',
                            'keiren', strict=True, catalog=catalog, backends=backends)
    assert [th.text for th in table.findall('thead/tr/th')] == ['Keiren game', *(LABELS[b] for b in backends)]
    games = sorted(g for g in catalog if g.startswith('mlsolver/games/Nestern='))
    assert len(games) == 14
    for game, tr in zip(games, table.findall('tbody/tr'), strict=True):
        assert tr[0].text == Path(game).stem
        for backend, td in zip(backends, tr[1:], strict=True):
            row = runs[backend][game]
            expected = row['outcome']
            if expected == 'complete':
                assert row['winner_check'] != 'contradiction'
                expected = f"{tuple(row['final_pair'])} in {row['seconds']:.2f} s"
            assert td.text == expected, (game, backend)


def test_nester_mu_followup_is_separate_from_map_minima():
    from family_benchmarks import fixed_maps
    document = json.loads((EXAMPLES / '08b-nester-mu.ipynb').read_bytes())
    cell = next(c for c in document['cells'] if c['id'] == 'fixed-maps')
    game = dict(id='Nester-mu-4', label='Nester-mu-4', fixed_map=True,
                PM_k_max=[3, 3], AD_k_max=[3, 2], t_max=3)
    followup = dict(game=game['id'], backend='PM', k=3, t=3, outcome='solved', seconds=0.25)
    sweep = dict(fixed_rows=[], followup_rows=[followup])
    tables = []
    exec(''.join(cell['source']), dict(minute=({'games': [game]}, sweep), fixed_maps=fixed_maps,
         HTML=str, display=lambda html: None, table=lambda headers, rows: tables.append((headers, rows))))
    minima, followups = tables
    assert all(not row[2] and not row[3] for row in minima[1])
    assert followups[1] == [['Nester-mu-4', (3, 3), 'solved', 0.25]]


def test_nester_mu_cap_table_covers_unmeasured_cells():
    from xml.etree import ElementTree
    from family_benchmarks import BACKENDS, manifest

    document = json.loads((EXAMPLES / '08b-nester-mu.ipynb').read_bytes())
    cell = next(c for c in document['cells'] if c['id'] == 'exclusions')
    table = ElementTree.fromstring(''.join(cell['outputs'][0]['data']['text/html']))
    assert [th.text for th in table.findall('./thead/tr/th')][3:] == list(BACKENDS)
    displayed = {(tr[0].text, int(tr[1].text), backend): td.text
                 for tr in table.findall('./tbody/tr') for backend, td in zip(BACKENDS, tr[3:], strict=True)}
    games = manifest('nester-mu')['games']
    recording = json.loads((EXAMPLES / 'nester-mu/fixed-tmax-3600s.json').read_bytes())
    expected = {(g['id'], k, b) for g in games for k, _ in recording['pairs'] for b in BACKENDS}
    outcomes = {(r['game'], r['k'], r['backend']): r['outcome'] for r in recording['fixed_rows']}
    assert displayed.keys() == expected
    assert {key for key, label in displayed.items() if label == 'not yet measured'} == expected - outcomes.keys()
    for key, outcome in outcomes.items():
        if outcome == 'timeout':
            assert 'open' in displayed[key]
        elif outcome == 'unsolved':
            assert 'excluded' in displayed[key]


@pytest.mark.parametrize('path', NOTEBOOKS, ids=lambda path: path.name)
def test_saved_outputs(path):
    from html import unescape
    notebook = json.loads(path.read_text(encoding='utf-8'))
    assert 'widgets' not in notebook['metadata']
    counts = []
    for cell in notebook['cells']:
        if cell['cell_type'] == 'code':
            counts.append(cell['execution_count'])
            assert isinstance(cell['execution_count'], int) and cell['execution_count'] > 0, (
                f'{path}: rerun scripts/execute_notebooks.py')
            assert 'execution' not in cell['metadata']
            assert not list(errors(cell)), path
            text = unescape(json.dumps(cell['outputs']))
            assert 'residual' not in text, path
            if '<th>dominion</th>' in text:
                assert '<th>dominion</th><th>won</th>' in text, path
                assert text.count('<th>dominion</th>') == text.count(
                    "dominion: vertices covered by this player's attractor decomposition (its tree); "
                    "won: every vertex this player wins, including vertices removed by preprocessing (+pre) "
                    "or earlier shaving rounds (+iter); unresolved: vertices neither player's search certified."), path
            for output in cell['outputs']:
                data = output.get('data', {})
                if ('application/vnd.jupyter.widget-view+json' in data or
                    ''.join(data.get('text/plain', [])).startswith('Static widget snapshot;')):
                    assert data.get('image/svg+xml') or data.get('text/html'), path
                for mime in ('image/svg+xml', 'text/html'):
                    if mime in data:
                        assert ''.join(data[mime]).isascii(), (path, mime)
                if output['output_type'] == 'execute_result':
                    assert output['execution_count'] == cell['execution_count']
            compile(''.join(cell['source']), str(path), 'exec')
    assert counts and all(a < b for a, b in zip(counts, counts[1:])), path
    assert any(cell.get('outputs') for cell in notebook['cells']), path
    first = ''.join(notebook['cells'][0]['source'])
    assert 'import strahler' in first and 'package_version' in first and 'strahler.version()' in first


@pytest.mark.parametrize('path', NOTEBOOKS, ids=lambda path: path.name)
def test_saved_outputs_hide_versions(path):
    notebook = json.loads(path.read_text(encoding='utf-8'))
    for cell in notebook['cells']:
        text = json.dumps(cell.get('outputs', []))
        assert not re.search(r'(?:strahler(?: package)?|libstrahler)\s+[0-9]+\.[0-9]+', text), path
    first = notebook['cells'][0]
    text = ''.join(''.join(output.get('text', [])) for output in first['outputs'])
    assert text == 'strahler package and library versions match\n'


def errors(value):
    if isinstance(value, dict):
        if value.get('output_type') == 'error':
            yield value
        for child in value.values():
            yield from errors(child)
    elif isinstance(value, list):
        for child in value:
            yield from errors(child)


@pytest.mark.parametrize('path', NOTEBOOKS, ids=lambda path: path.name)
def test_execute_notebook(path, tmp_path):
    nbformat = pytest.importorskip('nbformat', reason='nbformat is needed for headless notebooks')
    nbclient = pytest.importorskip('nbclient', reason='nbclient is needed for headless notebooks')
    pytest.importorskip('ipykernel')
    pytest.importorskip('anywidget')
    from jupyter_client import KernelManager
    from jupyter_client.kernelspec import KernelSpecManager

    kernels = tmp_path / 'kernels'
    spec = kernels / 'strahler-test'
    spec.mkdir(parents=True)
    (spec / 'kernel.json').write_text(json.dumps(dict(
        argv=[sys.executable, '-m', 'ipykernel_launcher', '-f', '{connection_file}'],
        display_name='strahler test venv', language='python')))
    manager = KernelManager(kernel_name='strahler-test',
                            kernel_spec_manager=KernelSpecManager(kernel_dirs=[str(kernels)]))
    notebook = nbformat.read(path, as_version=4)
    client = nbclient.NotebookClient(notebook, km=manager, timeout=60, allow_errors=False,
                                    resources={'metadata': {'path': str(EXAMPLES)}})
    started = perf_counter()
    # Test kernels inherit STRAHLER_LIB/PYTHONPATH from Meson or the wheel job.
    client.execute(cleanup_kc=True, env={**os.environ, 'IPYTHONDIR': str(tmp_path / 'ipython'),
                        'JUPYTER_CONFIG_DIR': str(tmp_path / 'jupyter')})
    elapsed = perf_counter() - started
    assert not list(errors(notebook)), list(errors(notebook))
    print(f'{path.name}: {elapsed:.2f}s')


def test_freeze_makes_all_static_mime_ascii(executor):
    import nbformat
    from html import unescape
    notebook = nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell('')])
    data = {'image/svg+xml': '<svg>ε</svg>', 'text/html': '<p>ε μ</p>'}
    notebook.cells[0].outputs = [nbformat.v4.new_output('display_data', data=data)]
    executor.freeze_outputs(notebook, {})
    for mime, text in notebook.cells[0].outputs[0].data.items():
        assert text.isascii() and 'ε' in unescape(text)


def test_metrics_table_counts_all_wins(monkeypatch, capsys):
    import strahler
    import notebook_support as support

    result = strahler.Result(json.dumps(dict(
        trees=[None, None], regions=[[0], []], initial_won=[[1], [10]],
        shaves=[dict(attracted=[[2, 3], [11]]), dict(attracted=[[3, 4], [12]])],
        complete=False, unresolved=[20],
        metrics=dict(trees=[dict(nodes=1, leaves=1, height=1, strahler=1),
                            dict(nodes=0, leaves=0, height=0, strahler=0)]))))
    assert support.won_vertices(result, 0) == {0, 1, 2, 3, 4}
    assert support.won_vertices(result, 1) == {10, 11, 12}
    tables = []
    monkeypatch.setattr(support, 'table', lambda headers, rows: tables.append((headers, rows)))
    support.metrics_table({'partial': result})
    headers, rows = tables[0]
    assert headers == ['backend', 'player', 'nodes', 'leaves', 'height', 'Strahler',
                       'dominion', 'won', 'complete', 'unresolved']
    assert rows == [['partial', 'Even', 1, 1, 1, 1, 1, 5, False, 1],
                    ['partial', 'Odd', 0, 0, 0, 0, 0, 3, False, 1]]
    assert capsys.readouterr().out == (
        "dominion: vertices covered by this player's attractor decomposition (its tree); "
        "won: every vertex this player wins, including vertices removed by preprocessing (+pre) "
        "or earlier shaving rounds (+iter); unresolved: vertices neither player's search certified.\n")
    assert result.data['shaves'][1]['attracted'][0] == [3, 4]


def test_notebook07_helpers():
    import runpy
    helper = runpy.run_path(str(EXAMPLES / 'otj22.py'))
    hk, count_events = helper['hk'], helper['count_events']
    from symmetric_lifting import (KARY_COLD_LIFTING, KARY_MEASUREMENTS, nester_formula,
                                   historical_maxima, history, _strahler)
    assert nester_formula(2) == 'nu X_1. mu X_2. (q_1 | <a>(X_1 & (q_2 | <a>X_2)))'
    assert nester_formula(3).startswith('nu X_1. mu X_2. nu X_3.')
    with pytest.raises(ValueError):
        nester_formula(0)
    for algorithm in ('lifting', 'lifting-sym'):
        rows = {(r['k'], r['kary']): r for r in KARY_MEASUREMENTS['rows'] if r['algorithm'] == algorithm}
        assert set(rows) == {(k, arity) for k in range(2, 17) for arity in (2, 3)}
        counts, complete = count_events(hk(4), algorithm, kary=2)
        assert complete and counts == {key: rows[4, 2][key] for key in counts}
    cold = {(r['k'], r['kary']): r for r in KARY_COLD_LIFTING['rows']}
    assert set(cold) == {(k, arity) for k in range(2, 17, 2) for arity in (2, 3)}
    assert KARY_COLD_LIFTING['version'] == '0.4.2.dev2+g6d4d24c'
    assert (cold[4, 2]['labels'], cold[4, 2]['attractor']) == (302, 149)
    assert historical_maxima() and {r['solver_build'] for r in history()}
    assert _strahler({'children': [{'node': {}}, {'node': {}}]}) == 2


def test_nester_fixtures():
    plain = {f'Nestern={n}.gm.bz2' for n in range(1, 8)}
    compact = {f'Nestern={n}_compact.gm.bz2' for n in (1, 2, 3, 4, 7, 8)}
    assert {p.name for p in (EXAMPLES / 'nester').glob('*.gm.bz2')} == plain | compact


def test_worker_deadline_keeps_the_last_finished_attempt(monkeypatch):
    import subprocess
    import symmetric_lifting as experiment
    def expire(*args, **kwargs):
        raise subprocess.TimeoutExpired('worker', 1, output=b'{"outcome":"partial","strahler":[1,0],"parameters":[{"H":3,"K":1,"t":2}]}\n{"unfinished"')
    monkeypatch.setattr(experiment.subprocess, 'run', expire)
    row = experiment.bounded_worker(dict(kind='nester'), 1)
    assert row['outcome'] == 'timeout' and row['strahler'] == [1, 0]
    assert row['stopped_by'] == '1 s deadline'
    assert row['parameters'] == [{'H': 3, 'K': 1, 't': 2}]


def test_nester_history_sources(tmp_path, monkeypatch, capsys):
    import symmetric_lifting as experiment
    examples = tmp_path / 'jupyter-examples'
    (examples / 'nester').mkdir(parents=True)
    extract = (EXAMPLES / 'nester/history.csv').read_bytes()
    (examples / 'nester/history.csv').write_bytes(extract)
    monkeypatch.setattr(experiment, 'HERE', examples)
    fallback = experiment.history()
    assert 'Full keiren/results.csv absent' in capsys.readouterr().out
    # The release zip and repository layouts both supply the full CSV.
    for base in (examples, tmp_path):
        (base / 'keiren').mkdir()
        (base / 'keiren/results.csv').write_bytes(extract + b'pgsolver,pgsolver/games/other.gm\n')
        assert experiment.history() == fallback
        assert not capsys.readouterr().out


@pytest.mark.parametrize('backend', ['lifting-adaptive', 'lifting', 'lifting-sym', 'zielonka'])
def test_nester_uses_untraced_solver_parameters(backend, monkeypatch, capsys):
    import resource
    from types import SimpleNamespace
    import strahler
    import symmetric_lifting as experiment
    calls = []
    parameters = [{'H': 9, 'K': 2, 't': 7}, {'H': 8, 'K': 2, 't': 6}]
    def solve(game, algorithm, **options):
        calls.append((algorithm, options))
        return SimpleNamespace(data=dict(complete=True, parameters=parameters,
            metrics=dict(trees=[dict(strahler=2), dict(strahler=1)]), trees=[None, None]))
    monkeypatch.setattr(strahler, 'decompose', solve)
    monkeypatch.setattr(resource, 'setrlimit', lambda *args: None)
    experiment._worker(dict(kind='nester', game='Nestern=1.gm.bz2', backend=backend))
    row = json.loads(capsys.readouterr().out)
    assert row['parameters'] == parameters and row['strahler'] == [2, 1]
    options = (dict(adaptive_t=True, tree_k=4, max_host_leaves=4096) if backend == 'lifting-adaptive'
               else dict(tree_k=1) if backend in ('lifting', 'lifting-sym') else {})
    assert calls == [('lifting' if backend == 'lifting-adaptive' else backend, options)]


def test_nester_pm_selects_full_simd_strahler(monkeypatch, capsys):
    import resource
    import symmetric_lifting as experiment
    import strahler
    calls = []
    def solve(game, **options):
        calls.append((options, os.environ.get('STRAHLER_PM_BACKEND')))
        return dict(rounds=[dict(complete=True, trees=[
            dict(tree=None, parameters=dict(k=1, t=0, depth=3)),
            dict(tree=None, parameters=dict(k=1, t=0, depth=3))])])
    monkeypatch.setenv('STRAHLER_PM_BACKEND', 'scalar')
    monkeypatch.setattr(strahler, 'progress_measures', solve)
    monkeypatch.setattr(resource, 'setrlimit', lambda *args: None)
    experiment._worker(dict(kind='nester', game='Nestern=1.gm.bz2', backend='pm-strahler'))
    assert calls == [(dict(algorithm='strahler', k=1, t=0), 'simd')]
    assert json.loads(capsys.readouterr().out)['outcome'] == 'complete'


def test_cabp_tables_with_inconclusive_fixed_probes():
    cells = {c['id']: ''.join(c['source']) for c in json.loads(
        (EXAMPLES / '09-adaptive-cabp-swp.ipynb').read_bytes())['cells']}
    limited = dict(game='branching', backend='PM', k=3, t=7, outcome='timeout')
    case = dict(game='branching', backend='PM', head_pair=None,
                head_record='threshold-600s.json', old_record=None)
    records = {'threshold-600s.json': {'fixed_rows': [limited]},
               'decisive-ad-sym-600s.json': {'fixed_rows': []},
               'comparison-600s.json': [case],
               'decisive-pm-iter-new-600s.json': {'fixed_rows': [dict(limited, outcome='memory')]},
               'decisive-pm-iter-old-600s.json': {'fixed_rows': [dict(limited, outcome='output limit')]}}
    tables = []
    namespace = dict(read=records.__getitem__, table=lambda _, rows: tables.append(rows), label=str)
    for name in ('threshold-probes', 'native-comparison'):
        exec(cells[name], namespace)
    assert tables[0][0][-2:] == ['timeout', 'unmeasured']
    assert all(r[-1].startswith('open') for r in tables[1])
    assert {r[-3] for r in tables[1]} == {'none', '7 (output limit)'}
    assert {r[-2] for r in tables[1]} == {'7 (memory)', '7 (timeout)'}
