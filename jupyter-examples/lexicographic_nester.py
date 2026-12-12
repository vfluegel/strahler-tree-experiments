"""Offline Nester experiments with shared exhaustive search orders in AD and PM."""

import argparse
import bz2
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from datetime import datetime, timezone
import hashlib
from html import escape
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
DATA = HERE / 'nester'
MANIFEST = DATA / 'plain-manifest.json'
RESULTS = DATA / 'lexicographic-results.json'
TIMEOUT_RESULTS = DATA / 'lexicographic-timeouts-60s.json'
FIVE_MINUTE_RESULTS = DATA / 'lexicographic-timeouts-300s.json'
FINAL_RESULTS = DATA / 'lexicographic-results-300s.json'
SYMMETRIC_RESULTS = DATA / 'lexicographic-symmetric-300s.json'
FRONTIER_RESULTS = DATA / 'lexicographic-timeouts-600s.json'
LATEST_RESULTS = DATA / 'lexicographic-results-600s.json'
REPEAT_SHAVING_RESULTS = DATA / 'lexicographic-repeat-shaving-600s.json'
REPEAT_SHAVING_FINAL_RESULTS = DATA / 'lexicographic-results-repeat-shaving-600s.json'
SIMD_RESULTS = DATA / 'lexicographic-simd-600s.json'
SIMD_FINAL_RESULTS = DATA / 'lexicographic-results-simd-600s.json'
RATIO_RESULTS = DATA / 'ratio-results-600s.json'
BOUNDARY_RESULTS = DATA / 'boundary-results-1800s.json'
BASE_BACKENDS = ('AD', 'AD+iter', 'PM', 'PM+iter')
SYMMETRIC_BACKENDS = ('AD-sym', 'AD-sym+iter')
BACKENDS = (*BASE_BACKENDS[:2], *SYMMETRIC_BACKENDS, *BASE_BACKENDS[2:])


def bounds(vertices, maximum):
    """Use the normalized priority bound and count tree heights in nodes."""
    if vertices < 1 or maximum < 0:
        raise ValueError('Expected a nonempty game and nonnegative priorities')
    t_max = vertices.bit_length() - 1
    ad_height = [(maximum + maximum % 2) // 2 + 1,
                 (maximum + (maximum % 2 == 0) - 1) // 2 + 1]
    depth = [(maximum + 1) // 2, maximum // 2 + 1]
    return dict(t_max=t_max, AD_height=ad_height, PM_depth=depth,
                AD_k_max=[min(h, t_max + 1) for h in ad_height],
                PM_k_max=[min(d + 1, t_max + 1) for d in depth])


def pairs(vertices, height):
    """The requested order: t runs to its cap before k changes."""
    t_max = vertices.bit_length() - 1
    for k in range(1, min(height, t_max + 1) + 1):
        for t in range(t_max + 1):
            yield k, t


def manifest():
    return json.loads(MANIFEST.read_text(encoding='utf-8'))['games']


def build_manifest():
    """Read the original PGSolver fixtures without retaining their graphs."""
    games = []
    for n in range(1, 8):
        path = DATA / f'Nestern={n}.gm.bz2'
        count = edges = 0
        priorities = set()
        with bz2.open(path, 'rt', encoding='utf-8') as stream:
            for line in stream:
                fields = line.split(None, 4)
                if not fields or not fields[0].isdigit():
                    continue
                count += 1
                priorities.add(int(fields[1]))
                edges += fields[3].rstrip(';').count(',') + 1
        ordered = sorted(priorities)
        maximum = ordered[0] % 2
        for priority in ordered[1:]:
            maximum += 1
            maximum += maximum % 2 != priority % 2
        games.append(dict(n=n, file=path.name, vertices=count, edges=edges,
                          priorities=len(priorities), normalized_maximum=maximum,
                          sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          **bounds(count, maximum)))
    document = dict(source='https://doi.org/10.6084/m9.figshare.6004130.v1',
                    archive='mlsolver', figshare_file=10792904, games=games)
    MANIFEST.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
    return games


def occupied_vertices(tree):
    stack = [tree]
    while stack:
        node = stack.pop()
        if node is not None:
            yield from node.get('vertices') or ()
            stack.extend(c.get('node', c) for c in reversed(node.get('children', ())))


def tree_vertices(tree):
    return set(occupied_vertices(tree))


def tree_strahler(tree):
    if tree is None:
        return 0
    order = [tree]
    for node in order:
        order.extend(c.get('node', c) for c in node.get('children', ()))
    numbers = {}
    for node in reversed(order):
        children = [numbers[id(c.get('node', c))] for c in node.get('children', ())]
        largest = max(children, default=1)
        numbers[id(node)] = largest + (children.count(largest) > 1)
    return numbers[id(tree)]


def label_priorities(node, path=()):
    roots = []
    stack = [(node, path, roots)]
    while stack:
        node, path, siblings = stack.pop()
        if node is None:
            siblings.append(None)
            continue
        name = 'ε' + ''.join(str(i + 1) for i in path)
        children = []
        siblings.append(dict(node, label=f"{name}: bound {node['h']}", children=children))
        stack.extend((node['children'][i], path + (i,), children)
                     for i in reversed(range(len(node['children']))))
    return roots[0]


def host_svg(k, t, height, title):
    """Draw the complete host with compact nodes so Nester-1 stays readable."""
    import strahler

    # Notebook U^k_{t,h}: genstree's argument order is (k, h, t).
    tree = strahler.genstree(k, height, t)['tree']
    nodes, edges = [], []
    leaves = 0

    def visit(node, level=0, path=()):
        nonlocal leaves
        children = []
        for i, child in enumerate(node.get('children', [])):
            child_node = child.get('node', child)
            placed = visit(child_node, level + 1, path + (i,))
            children.append(placed)
            edges.append((placed, child.get('label', '')))
        if children:
            x = (children[0]['x'] + children[-1]['x']) / 2
        else:
            x = 65 + 25 * leaves
            leaves += 1
        placed = dict(x=x, y=65 + 70 * level, level=level,
                      path='root' + ''.join(f'/{p + 1}' for p in path))
        nodes.append(placed)
        for child in children:
            child['parent'] = placed
        return placed

    visit(tree)
    width, svg_height = max(450, 90 + 25 * leaves), 110 + 70 * (height - 1)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {svg_height}" '
             f'width="{width}" height="{svg_height}" role="img" '
             f'aria-label="{escape(title, quote=True)}" style="background:white;font:12px system-ui,sans-serif">',
             f'<title>{escape(title)}</title><rect width="100%" height="100%" fill="white"/>',
             f'<text x="12" y="19" font-size="14">{escape(title)}</text>',
             f'<text x="12" y="38" fill="#475569">{len(nodes)} nodes, {leaves} leaves, '
             f'{height} node levels (root included)</text>']
    for child, label in edges:
        parent = child['parent']
        parts.append(f'<line x1="{parent["x"]}" y1="{parent["y"]}" '
                     f'x2="{child["x"]}" y2="{child["y"]}" stroke="#94a3b8"/>')
        parts.append(f'<text x="{child["x"] + 4}" y="{child["y"] - 12}" '
                     f'font-size="10" fill="#475569">{escape(label or "ε")}</text>')
    for node in nodes:
        parts.append(f'<circle cx="{node["x"]}" cy="{node["y"]}" r="4" fill="#1d4ed8">'
                     f'<title>{escape(node["path"])}, level {node["level"]}</title></circle>')
    for level in range(height):
        parts.append(f'<text x="8" y="{69 + 70 * level}" fill="#475569">{level}</text>')
    parts.append('</svg>')
    return ''.join(parts).encode('ascii', 'xmlcharrefreplace').decode('ascii')


def winner_digest(vertices):
    digest = hashlib.sha256()
    for vertex in sorted(vertices):
        digest.update(f'{vertex}\n'.encode('ascii'))
    return digest.hexdigest()


def summarize(document, backend, info):
    """Keep final-tree metrics separate from wins accumulated by shaving."""
    if backend.startswith('AD'):
        # U^k_{t,h}: AD reports k as K and h as H.
        parameters = document['parameters']
        won = [set(v) for v in document['regions']]
        for p in range(2):
            won[p].update(document['initial_won'][p])
            for shave in document['shaves']:
                won[p].update(shave['attracted'][p])
        numbers = [m['strahler'] for m in document['metrics']['trees']]
        complete = document['complete']
        unresolved = len(document['unresolved'])
        k, t = max(p['K'] for p in parameters), parameters[0]['t']
        attempts = (k - 1) * (info['t_max'] + 1) + t + 1
        rounds = len(document['shaves']) + 1
        if backend.endswith('+iter'):
            # A final empty residual is a verdict, rather than another solve.
            attempts = len(document['shaves']) + int(
                bool(document['unresolved']) or any(document['regions']))
        budget = document['budget_exhausted']
        example = dict(parameters=parameters, trees=document['trees'],
                       shaves=document['shaves'])
    else:
        # PM reports k and t directly; its host height is h = depth + 1.
        last = document['rounds'][-1]
        parameters = [p['parameters'] for p in last['trees']]
        won = [set(), set()]
        for round_ in document['rounds']:
            for p, player in enumerate(round_['trees']):
                won[p].update(tree_vertices(player['tree']))
                won[p].update(player['attracted'])
                won[p].update(player['shaved'])
        numbers = [tree_strahler(p['tree']) for p in last['trees']]
        complete = last['complete']
        unresolved = len(last['unresolved'])
        k, t = max(p['k'] for p in parameters), parameters[0]['t']
        attempts = last['round']
        rounds = len(document['rounds'])
        budget = False
        example = dict(parameters=parameters, rounds=document['rounds'])
    assert not won[0] & won[1]
    assert sum(map(len, won)) + unresolved == info['vertices']
    result = dict(outcome='complete' if complete else 'host limit' if budget else 'partial',
                  k=k, t=t, attempts=attempts, rounds=rounds, parameters=parameters,
                  tree_strahler=numbers, won=list(map(len, won)), unresolved=unresolved,
                  winner_sha256=[winner_digest(w) for w in won])
    if info['n'] == 1:
        result['example'] = example
    return result


def worker(request):
    """Use the ABI directly so a million-vertex input needs no Python graph copy."""
    import resource
    import strahler
    from strahler import _native

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.platform.startswith('linux'):
        limit = request['memory_gib'] * 1024**3
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    info = request['game']
    backend = request['backend']
    raw = bz2.decompress((DATA / info['file']).read_bytes())
    handle = _native.call('game_parse', raw, len(raw), handle=True)
    del raw
    try:
        options = dict(search=request.get('search', 'lexicographic'))
        if backend.endswith('+iter'):
            options['iter_shave'] = True
        if 'start_pair' in request:
            options.update(start_k=request['start_pair'][0], start_t=request['start_pair'][1])
        if backend.startswith('AD'):
            options['max_host_leaves'] = 2 * sys.maxsize + 1
            algorithm = 'lifting-sym' if backend in SYMMETRIC_BACKENDS else 'lifting'
            flags = _native.options(None, options, algorithm)
            text = _native.call('decompose', handle, flags, len(flags),
                                _native.Callback(), None)
        else:
            os.environ['STRAHLER_PM_BACKEND'] = 'simd'
            flags = _native.options(None, dict(algorithm='strahler', **options))
            text = _native.call('progress_measures', handle, flags, len(flags))
        document = json.loads(text)
        del text
        result = summarize(document, backend, info)
        if request.get('record_pairs'):
            result['final_pair'] = [result['k'], result['t']]
            if backend.endswith('+iter'):
                result['round_pairs'] = (document['round_pairs'] if backend.startswith('AD') else
                    [[max(p['parameters']['k'] for p in r['trees']),
                      r['trees'][0]['parameters']['t']] for r in document['rounds']])
                result['rounds'] = len(result['round_pairs'])
                result['attempts'] = result['rounds']
            elif backend.startswith('AD'):
                if options['search'] == 'ratio':
                    # Full-game AD retains only the final pair without a trace.
                    result.pop('attempts', None)
                elif 'start_pair' in request:
                    k, t = request['start_pair']
                    result['attempts'] -= (k - 1) * (info['t_max'] + 1) + min(t, info['t_max'])
        result['version'] = strahler.version()
        print(json.dumps(result), flush=True)
    finally:
        _native.library().strahler_game_free(handle)


def measure_case(game, backend, seconds=30, memory_gib=2, *, search=None, start_pair=None):
    if backend not in BACKENDS:
        raise ValueError(f'Unknown backend: {backend}')
    request = dict(game=game, backend=backend, memory_gib=memory_gib)
    if search is not None:
        request.update(search=search, record_pairs=True)
    if start_pair is not None:
        request['start_pair'] = list(start_pair)
    started = perf_counter()
    try:
        process = subprocess.run([sys.executable, str(Path(__file__).resolve()), 'worker'],
                                 input=json.dumps(request), text=True, capture_output=True,
                                 timeout=seconds)
        if process.returncode == 0:
            result = json.loads(process.stdout)
        else:
            detail = process.stderr.strip().splitlines()[-1] if process.stderr.strip() else ''
            memory = any(w in detail.lower() for w in ('memory', 'allocat', 'failed to build'))
            killed = process.returncode in (-signal.SIGKILL, -signal.SIGSEGV)
            result = dict(outcome='out of memory' if memory else 'killed' if killed else 'error',
                          detail=detail[:300], returncode=process.returncode)
    except subprocess.TimeoutExpired:
        result = dict(outcome='timeout', detail=f'{seconds:g} s wall deadline')
    if start_pair is not None:
        result['start_pair'] = list(start_pair)
    return dict(n=game['n'], backend=backend, seconds=round(perf_counter() - started, 4),
                timeout_seconds=seconds, memory_gib=memory_gib, **result)


def check_agreement(rows):
    """Every completed backend must agree on both original winning regions."""
    for n in range(1, 8):
        solved = [r for r in rows if r['n'] == n and r['outcome'] == 'complete']
        assert len({tuple(r['winner_sha256']) for r in solved}) <= 1, f'n={n}: winners disagree'


def recorded_results():
    document = json.loads(RESULTS.read_text(encoding='utf-8'))
    expected = {(n, backend) for n in range(1, 8)
                for backend in document.get('backends', BASE_BACKENDS)}
    assert len(document['rows']) == len(expected)
    assert {(r['n'], r['backend']) for r in document['rows']} == expected
    assert document['fixtures'] == {g['file']: g['sha256'] for g in manifest()}
    check_agreement(document['rows'])
    return document


def recorded_timeout_results(path=None, baseline_path=None):
    path = Path(path) if path is not None else TIMEOUT_RESULTS
    baseline_path = Path(baseline_path) if baseline_path is not None else RESULTS
    original = recorded_results()
    baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    document = json.loads(path.read_text(encoding='utf-8'))
    expected = {(r['n'], r['backend']) for r in baseline['rows'] if r['outcome'] == 'timeout'}
    if document.get('stop_after_n') is not None:
        expected = {key for key in expected if key[0] <= document['stop_after_n']}
    assert len(document['rows']) == len(expected)
    assert document['cases'] == len(expected)
    assert {(r['n'], r['backend']) for r in document['rows']} == expected
    assert document['baseline_sha256'] == hashlib.sha256(baseline_path.read_bytes()).hexdigest()
    assert document['fixtures'] == baseline['fixtures'] == original['fixtures']
    check_agreement([*original['rows'], *baseline['rows'], *document['rows']])
    return document


def recorded_symmetric_results():
    document = json.loads(SYMMETRIC_RESULTS.read_text(encoding='utf-8'))
    expected = {(n, backend) for n in range(1, 8) for backend in SYMMETRIC_BACKENDS}
    assert document['backends'] == list(SYMMETRIC_BACKENDS)
    assert len(document['rows']) == len(expected)
    assert {(r['n'], r['backend']) for r in document['rows']} == expected
    assert document['fixtures'] == {g['file']: g['sha256'] for g in manifest()}
    for row in document['rows']:
        assert row['timeout_seconds'] == document['timeout_seconds']
        assert row['memory_gib'] == document['memory_gib']
        if row['n'] > document.get('stop_after_n', 7):
            assert row['outcome'] == 'not measured' and 'seconds' not in row
        else:
            assert row['outcome'] != 'not measured'
    check_agreement(document['rows'])
    return document


def _consolidated_results(include_symmetric=True):
    sources = [(RESULTS, recorded_results()),
               (TIMEOUT_RESULTS, recorded_timeout_results()),
               (FIVE_MINUTE_RESULTS,
                recorded_timeout_results(FIVE_MINUTE_RESULTS, TIMEOUT_RESULTS))]
    final = sources[-1][1]
    backends = BASE_BACKENDS
    if include_symmetric and SYMMETRIC_RESULTS.exists():
        symmetric = recorded_symmetric_results()
        assert symmetric['timeout_seconds'] == final['timeout_seconds']
        assert symmetric['memory_gib'] == final['memory_gib']
        assert symmetric.get('stop_after_n') == final.get('stop_after_n')
        sources.append((SYMMETRIC_RESULTS, symmetric))
        backends = BACKENDS
    rows = {}
    recordings = {}
    for path, document in sources:
        recordings[path.name] = dict(
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            **{key: document[key] for key in ('version', 'library_sha256', 'recorded_utc',
                                             'machine', 'memory_cap_enforced')},
            jobs=document.get('jobs', 1))
        for row in document['rows']:
            rows[row['n'], row['backend']] = dict(row, recording=path.name)
    stop_after_n = final.get('stop_after_n')
    if stop_after_n is not None:
        for key in rows:
            if key[0] > stop_after_n and rows[key]['outcome'] != 'complete':
                rows[key] = dict(n=key[0], backend=key[1], outcome='not measured',
                                 detail=f'Beyond the Nester-{stop_after_n} frontier',
                                 timeout_seconds=final['timeout_seconds'], memory_gib=final['memory_gib'],
                                 recording=(SYMMETRIC_RESULTS.name if key[1] in SYMMETRIC_BACKENDS
                                            else FIVE_MINUTE_RESULTS.name))
    ordered = [rows[n, backend] for n in range(1, 8) for backend in backends]
    assert all(r['timeout_seconds'] <= final['timeout_seconds'] for r in ordered)
    assert all(r['timeout_seconds'] == final['timeout_seconds']
               for r in ordered if r['outcome'] == 'timeout')
    assert all(r['memory_gib'] == final['memory_gib'] for r in ordered)
    check_agreement(ordered)
    document = dict(search='lexicographic', timeout_seconds=final['timeout_seconds'],
                    memory_gib=final['memory_gib'], fixtures=final['fixtures'],
                    recordings=recordings, rows=ordered)
    if stop_after_n is not None:
        document['stop_after_n'] = stop_after_n
        document['stop_reason'] = final.get('stop_reason', f'Stopped after Nester-{stop_after_n}')
    return document


def collect_results(output=None):
    """Publish one result per case, retaining the original measurement provenance."""
    if SIMD_RESULTS.exists():
        output = Path(output) if output is not None else SIMD_FINAL_RESULTS
        if output.resolve() in (FINAL_RESULTS.resolve(), LATEST_RESULTS.resolve(),
                                REPEAT_SHAVING_FINAL_RESULTS.resolve()):
            raise ValueError('Keep the earlier recordings; write the SIMD comparison to a new file')
        document = _fresh_consolidated_results(SIMD_RESULTS, REPEAT_SHAVING_FINAL_RESULTS)
        temporary = output.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
        temporary.replace(output)
        return document
    if REPEAT_SHAVING_RESULTS.exists():
        output = Path(output) if output is not None else REPEAT_SHAVING_FINAL_RESULTS
        if output.resolve() in (FINAL_RESULTS.resolve(), LATEST_RESULTS.resolve()):
            raise ValueError('Keep the earlier recordings; write the fresh comparison to a new file')
        document = _repeat_shaving_consolidated_results()
        temporary = output.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
        temporary.replace(output)
        return document
    extended = FRONTIER_RESULTS.exists()
    output = Path(output) if output is not None else LATEST_RESULTS if extended else FINAL_RESULTS
    if extended and output.resolve() == FINAL_RESULTS.resolve():
        raise ValueError('Keep the five-minute baseline; write the extended results to a new file')
    document = _frontier_consolidated_results() if extended else _consolidated_results()
    temporary = output.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
    temporary.replace(output)
    return document


def recorded_final_results():
    if SIMD_FINAL_RESULTS.exists():
        document = json.loads(SIMD_FINAL_RESULTS.read_text(encoding='utf-8'))
        assert document == _fresh_consolidated_results(SIMD_RESULTS, REPEAT_SHAVING_FINAL_RESULTS)
        return document
    if REPEAT_SHAVING_FINAL_RESULTS.exists():
        document = json.loads(REPEAT_SHAVING_FINAL_RESULTS.read_text(encoding='utf-8'))
        assert document == _repeat_shaving_consolidated_results()
        return document
    extended = LATEST_RESULTS.exists()
    path = LATEST_RESULTS if extended else FINAL_RESULTS
    document = json.loads(path.read_text(encoding='utf-8'))
    assert document == (_frontier_consolidated_results() if extended else _consolidated_results())
    return document


def _frontier_summary(backend, baseline, rows, stopped=None):
    solved = [r['n'] for r in [*baseline['rows'], *rows]
              if r['backend'] == backend and r['outcome'] == 'complete']
    return dict(last_solved_n=max(solved, default=0),
                stopped_at_n=stopped['n'] if stopped else None,
                outcome=stopped['outcome'] if stopped else 'complete')


def recorded_frontier_results(path=None, baseline_path=None):
    path = Path(path) if path is not None else FRONTIER_RESULTS
    baseline_path = Path(baseline_path) if baseline_path is not None else FINAL_RESULTS
    baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    document = json.loads(path.read_text(encoding='utf-8'))
    fresh = document.get('rerun_all', False)
    expected = {(r['n'], r['backend']) for r in baseline['rows']
                if (fresh or r['outcome'] in ('timeout', 'not measured'))
                and r['n'] <= document.get('max_n', 7)}
    if fresh:
        assert document['iter_shave_policy'] == 'repeat-until-stalled'
    assert document['complete'] and document['backends'] == list(BACKENDS)
    assert document['baseline_sha256'] == hashlib.sha256(baseline_path.read_bytes()).hexdigest()
    assert document['fixtures'] == baseline['fixtures']
    assert document['planned_cases'] == len(expected) == len(document['rows'])
    by_case = {(r['n'], r['backend']): r for r in document['rows']}
    assert by_case.keys() == expected
    assert document['cases'] == sum(r['outcome'] != 'not measured' for r in document['rows'])
    for backend in BACKENDS:
        stopped = None
        for n, b in sorted(expected):
            if b != backend:
                continue
            row = by_case[n, b]
            assert row['timeout_seconds'] == document['timeout_seconds']
            assert row['memory_gib'] == document['memory_gib']
            if stopped is not None:
                assert row['outcome'] == 'not measured' and 'seconds' not in row
                assert row['frontier_n'] == stopped['n']
            else:
                assert row['outcome'] != 'not measured' and 'seconds' in row
                if row['outcome'] != 'complete':
                    stopped = row
        assert document['frontiers'][backend] == _frontier_summary(
            backend, dict(rows=[]) if fresh else baseline, document['rows'], stopped)
    check_agreement([*baseline['rows'], *document['rows']])
    return document


def _frontier_consolidated_results():
    baseline = _consolidated_results()
    assert baseline == json.loads(FINAL_RESULTS.read_text(encoding='utf-8'))
    extension = recorded_frontier_results()
    assert extension['memory_gib'] == baseline['memory_gib']
    by_case = {(r['n'], r['backend']): r for r in baseline['rows']}
    for row in extension['rows']:
        by_case[row['n'], row['backend']] = dict(row, recording=FRONTIER_RESULTS.name)
    recordings = dict(baseline['recordings'])
    recordings[FRONTIER_RESULTS.name] = dict(
        sha256=hashlib.sha256(FRONTIER_RESULTS.read_bytes()).hexdigest(),
        **{key: extension[key] for key in ('version', 'library_sha256', 'recorded_utc',
                                          'machine', 'memory_cap_enforced', 'jobs')})
    rows = [by_case[g['n'], b] for g in manifest() for b in BACKENDS]
    check_agreement(rows)
    return dict(search='lexicographic', timeout_seconds=extension['timeout_seconds'],
                memory_gib=extension['memory_gib'], fixtures=baseline['fixtures'],
                recordings=recordings, frontiers=extension['frontiers'], rows=rows)


def _repeat_shaving_consolidated_results():
    return _fresh_consolidated_results(REPEAT_SHAVING_RESULTS, LATEST_RESULTS)


def _fresh_consolidated_results(source, baseline):
    document = recorded_frontier_results(source, baseline)
    assert document['rerun_all']
    metadata = dict(
        sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        **{key: document[key] for key in ('version', 'library_sha256', 'recorded_utc',
                                         'machine', 'memory_cap_enforced', 'jobs')})
    rows = {(r['n'], r['backend']): dict(r, recording=source.name)
            for r in document['rows']}
    return dict(search='lexicographic', timeout_seconds=document['timeout_seconds'],
                memory_gib=document['memory_gib'], fixtures=document['fixtures'],
                iter_shave_policy=document['iter_shave_policy'], rerun_all=True,
                recordings={source.name: metadata},
                frontiers=document['frontiers'],
                rows=[rows[g['n'], b] for g in manifest() for b in BACKENDS])


def _run_metadata(games):
    import strahler
    from strahler import _native

    return dict(search='lexicographic', version=strahler.version(),
                pm_algorithm='strahler',
                library_sha256=hashlib.sha256(Path(_native.library()._name).read_bytes()).hexdigest(),
                lifting_backends={'STRAHLER_AD_BACKEND': os.environ.get('STRAHLER_AD_BACKEND', 'auto'),
                                  'STRAHLER_PM_BACKEND': 'simd'},
                recorded_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                machine=f'{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs',
                memory_cap_enforced=sys.platform.startswith('linux'),
                fixtures={g['file']: g['sha256'] for g in games}, rows=[])


def run_all(seconds=30, memory_gib=2, output=RESULTS, *, backends=BACKENDS,
            jobs=1, stop_after_n=None):
    """Measure selected methods, checkpointing and resuming under fixed limits."""
    if jobs < 1 or seconds <= 0 or memory_gib < 1:
        raise ValueError('Use positive time, memory and worker limits')
    if not backends or len(set(backends)) != len(backends) or not set(backends) <= set(BACKENDS):
        raise ValueError('Choose distinct supported backends')
    games = manifest()
    if stop_after_n is not None and not 1 <= stop_after_n <= max(g['n'] for g in games):
        raise ValueError('The stopping instance must be in the manifest')
    output = Path(output)
    settings = dict(backends=list(backends), timeout_seconds=seconds,
                    memory_gib=memory_gib, jobs=jobs)
    if stop_after_n is not None:
        settings['stop_after_n'] = stop_after_n
    metadata = _run_metadata(games)
    if output.exists():
        document = json.loads(output.read_text(encoding='utf-8'))
        for key, value in settings.items():
            assert document[key] == value
        assert document.get('stop_after_n') == stop_after_n
        for key in ('search', 'version', 'library_sha256', 'fixtures', 'memory_cap_enforced', 'lifting_backends'):
            assert document.get(key) == metadata.get(key)
    else:
        document = dict(metadata, **settings)
    rows = {(r['n'], r['backend']): r for r in document['rows']}
    expected = {(g['n'], b) for g in games for b in backends}
    assert len(rows) == len(document['rows']) and rows.keys() <= expected
    for game in games:
        if stop_after_n is not None and game['n'] > stop_after_n:
            for backend in backends:
                rows[game['n'], backend] = dict(
                    n=game['n'], backend=backend, outcome='not measured',
                    detail=f'Beyond the Nester-{stop_after_n} frontier',
                    timeout_seconds=seconds, memory_gib=memory_gib)

    def checkpoint():
        document['rows'] = [rows[g['n'], b] for g in games for b in backends
                            if (g['n'], b) in rows]
        check_agreement(document['rows'])
        temporary = output.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
        temporary.replace(output)

    def measure(case):
        game, backend = case
        print(f"Starting n={game['n']} {backend} ({seconds:g} s)", flush=True)
        return measure_case(game, backend, seconds, memory_gib)

    pending = [(g, b) for g in games for b in backends if (g['n'], b) not in rows]
    checkpoint()
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(measure, case) for case in pending]
        for future in as_completed(futures):
            row = future.result()
            rows[row['n'], row['backend']] = row
            checkpoint()
            print(f"n={row['n']} {row['backend']}: {row['outcome']}, "
                  f"(k,t)=({row.get('k', '?')},{row.get('t', '?')}), "
                  f"{row['seconds']:.2f} s", flush=True)
    return document


def run_frontiers(seconds=600, memory_gib=2, output=None, baseline_path=None, jobs=2,
                  rerun_all=False, mode=None, max_n=None):
    """Run increasing n to each method's first failure, optionally remeasuring all cases."""
    if jobs < 1 or seconds <= 0 or memory_gib < 1:
        raise ValueError('Use positive time, memory and worker limits')
    if mode not in (None, 'ratio', 'boundary'):
        raise ValueError('Unknown frontier mode')
    if mode is not None:
        rerun_all = True
    games = manifest()
    if max_n is not None and not 1 <= max_n <= max(g['n'] for g in games):
        raise ValueError('The stopping instance must be in the manifest')
    baseline_path = Path(baseline_path) if baseline_path is not None else (
        LATEST_RESULTS if rerun_all else FINAL_RESULTS)
    output = Path(output) if output is not None else (
        DATA / f'{mode}-results-{seconds:g}s.json' if mode else
        REPEAT_SHAVING_RESULTS if rerun_all else FRONTIER_RESULTS)
    if output.resolve() == baseline_path.resolve():
        raise ValueError('Keep the baseline; write reruns to a separate file')
    baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    expected = {(g['n'], b) for g in games for b in BACKENDS}
    by_case = {(r['n'], r['backend']): r for r in baseline['rows']}
    assert len(baseline['rows']) == len(by_case) == len(expected)
    assert by_case.keys() == expected
    assert all(r['outcome'] in ('complete', 'timeout', 'not measured') for r in baseline['rows'])
    selected = {key for key, row in by_case.items()
                if (rerun_all or row['outcome'] != 'complete') and key[0] <= (max_n or 7)}
    timeouts = [row for row in baseline['rows'] if row['outcome'] == 'timeout']
    if not rerun_all and timeouts and seconds <= max(r['timeout_seconds'] for r in timeouts):
        raise ValueError('Use a larger deadline than the baseline timeout')
    metadata = _run_metadata(games)
    if mode is not None:
        metadata['search'] = 'ratio' if mode == 'ratio' else 'lexicographic'
        for game in games:
            assert hashlib.sha256((DATA / game['file']).read_bytes()).hexdigest() == game['sha256']
    assert baseline['fixtures'] == metadata['fixtures']
    settings = dict(baseline_file=baseline_path.name,
                    baseline_sha256=hashlib.sha256(baseline_path.read_bytes()).hexdigest(),
                    backends=list(BACKENDS), timeout_seconds=seconds,
                    memory_gib=memory_gib, jobs=jobs, planned_cases=len(selected))
    if rerun_all:
        settings.update(rerun_all=True, iter_shave_policy='repeat-until-stalled')
    if mode is not None:
        settings['mode'] = mode
    if max_n is not None:
        settings['max_n'] = max_n
    if output.exists():
        document = json.loads(output.read_text(encoding='utf-8'))
        assert document.get('rerun_all', False) == rerun_all
        assert document.get('mode') == mode and document.get('max_n') == max_n
        for key, value in settings.items():
            assert document[key] == value
        for key in ('search', 'version', 'library_sha256', 'fixtures', 'memory_cap_enforced', 'lifting_backends'):
            assert document.get(key) == metadata.get(key)
    else:
        document = dict(metadata, **settings, frontiers={}, complete=False, cases=0)
    rows = {(r['n'], r['backend']): r for r in document['rows']}
    assert len(rows) == len(document['rows']) and rows.keys() <= selected
    frontiers = {}
    summary_baseline = dict(rows=[]) if rerun_all else baseline
    plans = {b: sorted(n for n, method in selected if method == b) for b in BACKENDS}

    def checkpoint():
        document['rows'] = [rows[g['n'], b] for g in games for b in BACKENDS
                            if (g['n'], b) in rows]
        document['frontiers'] = {b: frontiers[b] for b in BACKENDS if b in frontiers}
        document['cases'] = sum(r['outcome'] != 'not measured' for r in rows.values())
        document['complete'] = len(frontiers) == len(BACKENDS)
        check_agreement([*baseline['rows'], *document['rows']])
        temporary = output.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
        temporary.replace(output)

    def measure(n, backend):
        print(f'Starting n={n} {backend} ({seconds:g} s)', flush=True)
        options = {}
        if mode is not None:
            options['search'] = metadata['search']
        if mode == 'boundary':
            options['start_pair'] = [1, 0] if n == 1 else rows[n - 1, backend]['final_pair']
        return measure_case(next(g for g in games if g['n'] == n), backend, seconds, memory_gib,
                            **options)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {}

        def advance(backend):
            for index, n in enumerate(plans[backend]):
                row = rows.get((n, backend))
                if row is None:
                    assert not any((later, backend) in rows for later in plans[backend][index + 1:])
                    futures[pool.submit(measure, n, backend)] = (n, backend)
                    return
                if row['outcome'] == 'complete':
                    continue
                assert row['outcome'] != 'not measured'
                for later in plans[backend][index + 1:]:
                    previous = rows.get((later, backend))
                    assert previous is None or previous['outcome'] == 'not measured'
                    rows[later, backend] = dict(
                        n=later, backend=backend, outcome='not measured', frontier_n=n,
                        detail=f"Beyond {backend}'s Nester-{n} frontier ({row['outcome']})",
                        timeout_seconds=seconds, memory_gib=memory_gib)
                frontiers[backend] = _frontier_summary(backend, summary_baseline, list(rows.values()), row)
                return
            frontiers[backend] = _frontier_summary(backend, summary_baseline, list(rows.values()))

        for backend in BACKENDS:
            advance(backend)
        checkpoint()
        while futures:
            completed, _ = wait(futures, return_when=FIRST_COMPLETED)
            for future in completed:
                key = futures.pop(future)
                row = future.result()
                assert (row['n'], row['backend']) == key
                rows[key] = row
                print(f"n={row['n']} {row['backend']}: {row['outcome']}, "
                      f"(k,t)=({row.get('k', '?')},{row.get('t', '?')}), "
                      f"{row['seconds']:.2f} s", flush=True)
                advance(key[1])
            checkpoint()
    return document


def run_ratio(seconds=600, memory_gib=2, output=None, jobs=2, max_n=None):
    return run_frontiers(seconds, memory_gib, output, jobs=jobs, mode='ratio', max_n=max_n)


def run_boundary(seconds=1800, memory_gib=2, output=None, jobs=2, max_n=None):
    return run_frontiers(seconds, memory_gib, output, jobs=jobs, mode='boundary', max_n=max_n)


def _recorded_search_results(path, mode):
    document = recorded_frontier_results(path, LATEST_RESULTS)
    assert document['mode'] == mode
    assert document['search'] == ('ratio' if mode == 'ratio' else 'lexicographic')
    assert len(document['library_sha256']) == 64 and document['version']
    rows = {(r['n'], r['backend']): r for r in document['rows']}
    for row in document['rows']:
        if mode == 'boundary' and row['outcome'] != 'not measured':
            assert row['start_pair'] == ([1, 0] if row['n'] == 1 else
                                         rows[row['n'] - 1, row['backend']]['final_pair'])
        if row['outcome'] != 'complete':
            continue
        assert row['final_pair'] == [row['k'], row['t']]
        assert row['k'] >= 1 and row['t'] >= (mode == 'ratio')
        if row['backend'].endswith('+iter'):
            assert len(row['round_pairs']) == row['rounds']
            assert row['round_pairs'][-1] == row['final_pair']
            if mode == 'boundary':
                assert row['round_pairs'][0] == row['start_pair']
            else:
                assert row['round_pairs'][0] == [1, 1]
                assert all(k >= 1 and t >= 1 for k, t in row['round_pairs'])
    return document


def recorded_ratio_results(path=None):
    return _recorded_search_results(Path(path) if path is not None else RATIO_RESULTS, 'ratio')


def recorded_boundary_results(path=None):
    return _recorded_search_results(Path(path) if path is not None else BOUNDARY_RESULTS, 'boundary')


def run_timeouts(seconds=60, memory_gib=2, output=None, baseline_path=None, jobs=1, stop_after_n=None):
    """Rerun just the baseline timeouts; resume completed cases in this output."""
    games = manifest()
    original = recorded_results()
    baseline_path = Path(baseline_path) if baseline_path is not None else RESULTS
    output = Path(output) if output is not None else TIMEOUT_RESULTS
    baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    document = json.loads(output.read_text(encoding='utf-8')) if output.exists() else None
    if document is not None:
        if stop_after_n is None:
            stop_after_n = document.get('stop_after_n')
        else:
            assert stop_after_n == document.get('stop_after_n')
    if jobs < 1:
        raise ValueError('Use at least one worker')
    assert baseline['fixtures'] == original['fixtures']
    selected = [r for r in baseline['rows'] if r['outcome'] == 'timeout']
    planned_cases = len(selected)
    if stop_after_n is not None:
        if not 1 <= stop_after_n <= max(g['n'] for g in games):
            raise ValueError('The stopping instance must be in the manifest')
        selected = [r for r in selected if r['n'] <= stop_after_n]
    if selected and seconds <= max(r['timeout_seconds'] for r in selected):
        raise ValueError('Use a larger deadline than the baseline timeout')
    baseline_sha256 = hashlib.sha256(baseline_path.read_bytes()).hexdigest()
    expected = {(r['n'], r['backend']) for r in selected}
    if document is not None:
        assert document['baseline_sha256'] == baseline_sha256
        assert document['timeout_seconds'] == seconds
        assert document['memory_gib'] == memory_gib
        assert document.get('jobs', 1) == jobs
        assert document['fixtures'] == baseline['fixtures']
        done = {(r['n'], r['backend']) for r in document['rows']}
        assert len(done) == len(document['rows']) and done <= expected
    else:
        document = dict(_run_metadata(games), baseline_file=baseline_path.name,
                        baseline_sha256=baseline_sha256,
                        timeout_seconds=seconds, memory_gib=memory_gib,
                        jobs=jobs, cases=len(selected), planned_cases=planned_cases)
        if stop_after_n is not None:
            document['stop_after_n'] = stop_after_n
        done = set()

    def measure(old):
        print(f"Starting n={old['n']} {old['backend']} ({seconds:g} s)", flush=True)
        return measure_case(games[old['n'] - 1], old['backend'], seconds, memory_gib)

    def checkpoint():
        temporary = output.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
        temporary.replace(output)

    def record(row):
        document['rows'].append(row)
        check_agreement([*original['rows'], *baseline['rows'], *document['rows']])
        checkpoint()
        print(f"n={row['n']} {row['backend']}: {row['outcome']}, "
              f"(k,t)=({row.get('k', '?')},{row.get('t', '?')}), "
              f"{row['seconds']:.2f} s", flush=True)

    pending = [r for r in selected if (r['n'], r['backend']) not in done]
    if not pending and not output.exists():
        checkpoint()
    if jobs == 1:
        for old in pending:
            record(measure(old))
    else:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = [pool.submit(measure, old) for old in pending]
            for future in as_completed(futures):
                record(future.result())
    return document


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('manifest', 'run', 'run-symmetric',
                                             'rerun-timeouts', 'run-ratio', 'run-boundary',
                                             'collect', 'worker'))
    parser.add_argument('--seconds', type=float)
    parser.add_argument('--memory-gib', type=int, default=2)
    parser.add_argument('--jobs', type=int)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--stop-after-n', '--max-n', dest='stop_after_n', type=int)
    parser.add_argument('--frontier', action='store_true',
                        help='Stop each method after its first failure; extend into unmeasured instances')
    parser.add_argument('--rerun-all', action='store_true',
                        help='Remeasure every case from n=1; requires --frontier')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.jobs is None:
        args.jobs = 2 if args.command in ('run-ratio', 'run-boundary') else 1
    if args.frontier and (args.command != 'rerun-timeouts' or args.stop_after_n is not None):
        parser.error('--frontier requires rerun-timeouts and excludes --stop-after-n')
    if args.rerun_all and not args.frontier:
        parser.error('--rerun-all requires --frontier')
    if args.command == 'manifest':
        build_manifest()
    elif args.command == 'collect':
        collect_results(args.output)
    elif args.command == 'worker':
        worker(json.load(sys.stdin))
    elif args.command in ('run-ratio', 'run-boundary'):
        if args.baseline is not None:
            parser.error('--baseline is not supported by run-ratio/run-boundary')
        ratio = args.command == 'run-ratio'
        (run_ratio if ratio else run_boundary)(
            args.seconds if args.seconds is not None else 600 if ratio else 1800,
            args.memory_gib, args.output, jobs=args.jobs, max_n=args.stop_after_n)
    elif args.command == 'run-symmetric':
        baseline = _consolidated_results(include_symmetric=False)
        run_all(args.seconds if args.seconds is not None else baseline['timeout_seconds'],
                args.memory_gib, args.output or SYMMETRIC_RESULTS,
                backends=SYMMETRIC_BACKENDS, jobs=args.jobs,
                stop_after_n=args.stop_after_n if args.stop_after_n is not None
                else baseline.get('stop_after_n'))
    elif args.command == 'rerun-timeouts':
        if args.frontier:
            run_frontiers(args.seconds if args.seconds is not None else 600,
                          args.memory_gib, args.output or (REPEAT_SHAVING_RESULTS if args.rerun_all
                                                         else FRONTIER_RESULTS),
                          baseline_path=args.baseline or (LATEST_RESULTS if args.rerun_all else None),
                          jobs=args.jobs, rerun_all=args.rerun_all)
        else:
            run_timeouts(args.seconds if args.seconds is not None else 60,
                         args.memory_gib, args.output or TIMEOUT_RESULTS,
                         baseline_path=args.baseline, jobs=args.jobs, stop_after_n=args.stop_after_n)
    else:
        run_all(args.seconds if args.seconds is not None else 30,
                args.memory_gib, args.output or RESULTS,
                jobs=args.jobs, stop_after_n=args.stop_after_n)


if __name__ == '__main__':
    main()
