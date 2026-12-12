"""Bounded CLI experiments and offline displays for protocol and ladder families."""

import argparse
import bz2
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import errno
import fcntl
import gzip
import hashlib
from html import escape
import json
import math
import os
from pathlib import Path
import platform
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from time import perf_counter, sleep

from family_pair_plan import (CABP_HEAD, CABP_PARENT, DOMINATED, HOST_DIAGNOSTICS, MEMORY,
                              memory_plan, mu_witness_sources, pair_plan, pm_kernel)
from fixed_pair_maps import grid_svg, legend_svg, pareto
from lexicographic_nester import BACKENDS, bounds, occupied_vertices, winner_digest

HERE = Path(__file__).resolve().parent
ORDERS = ('lexicographic', 'ratio', 'table')
SHAVING_ORDERS = ('skip-chain', 'skip-chain-tab')
SUPPORTED_ORDERS = (*ORDERS, 'monotone-tab', *SHAVING_ORDERS)
FIXED_BACKENDS = ('AD-sym', 'AD-sym+iter', 'PM', 'PM+iter')
BASELINES = ('zielonka', 'zielonka@oink')
BASELINE_CONCURRENCY = 'One case at a time for both local Zielonka and Oink, including references.'
ROOT = HERE.parent
WORKER_FILES = ('jupyter-examples/family_benchmarks.py', 'jupyter-examples/family_pair_plan.py',
                'jupyter-examples/fixed_pair_maps.py', 'jupyter-examples/lexicographic_nester.py',
                'scripts/gen_host_order.py')
# Worker bundle and entry point used by the shipped CABP launcher.
SHIPPED_CABP_REVISION = '186d25a78eba25c6998ce92826e9c3199eb35a9b'
SHIPPED_CABP_WORKER = ('9f255ac1ad92d0210653a12d368be8346850a329cebac631483c948770a4620b',
                       '6e98bbf25c3e1d4d0ce89f7864a133272ba4c96c63b92fe49083cf87f389bdf4')
SHIPPED_CABP_PLAN = '144dc661b4958dcd235d14b2c3f588dcccb8e6ebdb5d300cc1d697fd1d3d4a61'
CABP_SWEEP_REVISION = '93068610bb69144d6f2a3168309c10fdf0434792'
CABP_SWEEP_BUNDLE = 'cc936b4c0f62617379cdb1759d6499cc41acef91f9af6f6c43bb3d11acbb79ac'
CABP_ANCHORS = {size: f'adaptive-data{size}-600s.json' for size in (2, 4)}
DEFAULT_BUILD = ROOT / '.cache/family-tools/local'
DEFAULT_OINK = ROOT / '.cache/simd-oink/build-zlk/oink'
DEFAULT_DEQUE = 1_000_000
OINK_FLAGS = ('--zlk', '-w', '1', '--no', '-v')
RESOURCE_LIMITS = ('timeout', 'memory', 'output limit')


def require(condition, message):
    if not condition:
        raise ValueError(message)


_lock = threading.Lock()


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def manifest(family, ids=None, *, include_generated=False):
    nester = family in ('nester', 'nester-mu')
    name = 'plain-manifest.json' if nester else 'manifest.json'
    directory = HERE / family
    document = json.loads((directory / name).read_text())
    if family == 'cabp' and (include_generated or ids and set(ids).difference(g['id'] for g in document['games'])):
        for g in json.loads((directory / 'generated/manifest.json').read_bytes())['games']:
            size, series = g['data_size'], g['series']
            document['games'].append(dict(g, id=f'cabp-{series}-data{size}', label=f'{series}, data={size}',
                                          parameter=size, dense_ids=True, generated=True, file='generated/' + g['file'],
                                          bitset_file=f"references/{g['bitset_sha256']}.winners.gz"))
    if nester:
        label = family.capitalize()
        document['games'] = [dict(g, id=f"{label}-{g['n']}", label=f"{label}-{g['n']}",
                                  series=family, parameter=g['n'], dense_ids=True,
                                  fixed_map=g['n'] in (4, 5), fixed_t_max=min(6, g['t_max']),
                                  fixed_k_max=6) for g in document['games']]
    for game in document['games']:
        require(sha256(directory / game['file']) == game['sha256'], f"Fixture checksum: {game['file']}")
        expected = bounds(game['vertices'], game['normalized_maximum'])
        require(all(game[key] == value for key, value in expected.items()), 'Invalid manifest bounds')
        require(game['dense_ids'], 'Winner bitsets require IDs 0..N-1')
        if 'bitset_file' in game:
            path = directory / game['bitset_file']
            require(sha256(path) == game['bitset_sha256'], f'Reference checksum: {path}')
            won = load_winners(path, game)
            check_partition(won, bytes(len(won[0])), game['vertices'])
            require([sum(map(int.bit_count, side)) for side in won] == game['won_even_odd'], 'Invalid reference counts')
    return select_games(document, ids)


def select_games(info, ids):
    if ids is None:
        return info
    games = [g for g in info['games'] if g['id'] in ids]
    if not ids or len(games) != len(ids):
        raise ValueError(f'Choose distinct game IDs from the manifest: {ids}')
    return dict(info, games=games)


def parse_pair(value):
    match = re.fullmatch(r'([1-9][0-9]*):(tmax|[0-9]+)', value)
    if not match:
        raise argparse.ArgumentTypeError('Expected K:T with K >= 1 and T >= 0 or tmax')
    k, t = match.groups()
    return int(k), t if t == 'tmax' else int(t)


def requested_pairs(game, backend, pairs):
    k_max = max(game['PM_k_max' if backend.startswith('PM') else 'AD_k_max'])
    result = set()
    for k, t in pairs:
        t = game['t_max'] if t == 'tmax' else t
        if not (1 <= k <= k_max and 0 <= t <= game['t_max']):
            raise ValueError(f"{game['id']} {backend}: ({k},{t}) exceeds the manifest bounds")
        result.add((k, t))
    return sorted(result)


def pin_file(source, target, digest, mode):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        copy = Path(tmp) / source.name
        shutil.copyfile(source, copy)
        require(sha256(copy) == digest, f'Manifest SHA mismatch: {source}')
        copy.chmod(mode)
        try:
            os.link(copy, target)
        except FileExistsError:
            require(sha256(target) == digest, f'Corrupt pinned file: {target}')
    return str(target)


def pin_binary(binary, directory, name):
    manifest = binary.with_name(binary.name + '.provenance.json')
    if not manifest.is_file():
        raise ValueError(f'Missing build-time provenance for {binary}. Run scripts/build_family_tools.py.')
    stamp = json.loads(manifest.read_text())
    digest = stamp['sha256']
    require(re.fullmatch('[a-f0-9]{64}', digest) and
            re.fullmatch('[a-f0-9]{40}', stamp['source_commit']) and
            re.fullmatch('[a-f0-9]{64}', stamp['patch_sha256']), 'Invalid build provenance')
    if name == 'oink':
        require(re.fullmatch('[a-f0-9]{40}', stamp['lace_commit']) and
                stamp['patch_sha256'] == sha256(ROOT / 'scripts/oink-family-benchmarks.patch'),
                'Oink needs build-time Lace and benchmark patch provenance')
    return pin_file(binary, directory / digest / name, digest, 0o555), stamp


def worker_digest(root):
    hashes = {name: sha256(root / name) for name in WORKER_FILES}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def pin_worker(directory, revision=None):
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        staged = Path(tmp) / 'bundle'
        for name in WORKER_FILES:
            path = staged / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if revision is None:
                shutil.copyfile(ROOT / name, path)
            else:
                path.write_bytes(subprocess.check_output(['git', 'show', f'{revision}:{name}'], cwd=ROOT))
            path.chmod(0o444)
        digest = worker_digest(staged)
        target = directory / digest
        try:
            staged.rename(target)
        except OSError as error:
            if error.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                raise
            require(worker_digest(target) == digest, f'Corrupt pinned worker bundle: {target}')
    return target / WORKER_FILES[0], digest


def backends_for_order(order, backends):
    return [b for b in backends if order not in SHAVING_ORDERS or b.endswith('+iter')]


def check_capabilities(paths, backends, orders, fixed_backends, reference_algorithm):
    for name, path in paths.items():
        help_text = subprocess.check_output([path, '--help'], text=True, stderr=subprocess.STDOUT)
        if name == 'oink':
            needed = ['--zlk', '--workers', '--no ', '--verify', '--lace-deque']
        else:
            pm = name == 'pg2pmdot'
            methods = [b for b in backends if b.startswith('PM' if pm else 'AD')]
            needed = ['json', '--stats', '--no-verify']
            if methods:
                requested = {order for order in orders if backends_for_order(order, methods)}
                if requested:
                    values = re.search(r'--search=([\w|-]+)', help_text)
                    require(values and requested <= set(values[1].split('|')), f'{path} lacks requested search orders')
                needed += (['strahler'] if pm else ['lifting', '--max-host-leaves'])
            if any(b.startswith('AD-sym') for b in methods):
                needed.append('lifting-sym')
            if any(b in fixed_backends for b in methods):
                needed += ['--k=', '--t='] if pm else ['--tree-k=', '--tree-t=']
            if any(b.endswith('+iter') for b in methods):
                needed.append('--iter-shave')
            if pm and 'PM+iter' in fixed_backends:
                needed.append('--repeat-fixed')
            if not pm and 'zielonka' in backends:
                needed += ['zielonka', '|winners']
            if not pm and reference_algorithm in ('zielonka', 'zielonka-sym'):
                needed.append(reference_algorithm)
        missing = [flag for flag in needed if flag not in help_text]
        require(not missing, f'{path} lacks required CLI capabilities {missing}')


def bit_vertices(bits):
    for index, byte in enumerate(bits):
        while byte:
            low = byte & -byte
            yield 8 * index + low.bit_length() - 1
            byte ^= low


def add_vertices(bits, vertices, count):
    for vertex in vertices:
        if not 0 <= vertex < count:
            raise ValueError('Vertex outside the fixture ID range')
        bits[vertex // 8] |= 1 << (vertex % 8)


def check_partition(won, unresolved, count, expected=None):
    """Check every original ID, including wins from all shaving rounds."""
    for index, (even, odd, left) in enumerate(zip(*won, unresolved)):
        mask = (1 << (count % 8)) - 1 if index == len(unresolved) - 1 and count % 8 else 255
        if even & odd or (even | odd) & left or (even | odd | left) != mask:
            raise ValueError('Certified wins and unresolved IDs do not partition the fixture')
        if expected is not None and (even & ~expected[0][index] or odd & ~expected[1][index]):
            raise ValueError('Certified winner disagrees with the independent reference')


def save_winners(path, won, game):
    header = dict(vertices=game['vertices'], fixture_sha256=game['sha256'],
                  layout='two byte arrays, Even then Odd, least significant bit first; IDs 0..N-1')
    raw = json.dumps(header, sort_keys=True).encode() + b'\n' + b''.join(won)
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix='.winners-', dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(gzip.compress(raw, mtime=0))
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def publish_winners(temporary, directory):
    """Immutable reference names let different-budget recordings share safely."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    digest = sha256(temporary)
    destination = directory / (digest + '.winners.gz')
    if destination.exists():
        if sha256(destination) != digest:
            raise ValueError('Existing content-addressed reference is corrupt')
    else:
        Path(temporary).replace(destination)
    return destination, digest


def load_winners(path, game):
    header, raw = gzip.decompress(Path(path).read_bytes()).split(b'\n', 1)
    header = json.loads(header)
    size = (game['vertices'] + 7) // 8
    if (header['vertices'] != game['vertices'] or
            header['fixture_sha256'] != game['sha256'] or len(raw) != 2 * size):
        raise ValueError('Reference belongs to a different fixture')
    return raw[:size], raw[size:]


def small_shape(node, remaining=None):
    """Keep occupied shape and counts; omit all individual vertex IDs."""
    if remaining is None:
        remaining = [64]
    roots = []
    stack = [(node, roots)]
    while stack:
        node, siblings = stack.pop()
        if node is None:
            siblings.append(None)
            continue
        remaining[0] -= 1
        if remaining[0] < 0:
            raise ValueError('Certificate has more than 64 nodes')
        children = []
        siblings.append(dict(h=node['h'], H=len(node['H']), T=len(node['T']), S=len(node['S']),
                             children=children))
        stack.extend((child, children) for child in reversed(node['children']))
    return roots[0]


def reduce_report(path, backend, game, reference=None, save_reference=None):
    """Parse selected JSON subtrees; never materialize the original game object."""
    import ijson

    def items(prefix):
        with Path(path).open('rb') as stream:
            yield from ijson.items(stream, prefix, use_float=True)

    count = game['vertices']
    size = (count + 7) // 8
    won, unresolved = [bytearray(size), bytearray(size)], bytearray(size)
    rounds, parameters, complete = 0, None, False
    shape, metrics = None, None
    if backend.startswith('PM'):
        for round_ in items('rounds.item'):
            rounds += 1
            complete = round_['complete']
            unresolved[:] = bytes(size)
            add_vertices(unresolved, round_['unresolved'], count)
            parameters = [p['parameters'] for p in round_['trees']]
            for player, result in enumerate(round_['trees']):
                # PM trees contain only occupied positions; the game was skipped.
                add_vertices(won[player], occupied_vertices(result['tree']), count)
                add_vertices(won[player], result['shaved'], count)
                add_vertices(won[player], result['attracted'], count)
    else:
        wanted = {'complete', 'parameters', 'regions.item', 'initial_won.item',
                  'shaves.item.attracted.item', 'unresolved.item', 'metrics'}
        if save_reference is not None:
            wanted.add('trees.item')
        indices = {key: 0 for key in ('regions.item', 'initial_won.item', 'shaves.item.attracted.item')}
        shapes, shape_valid = [], True
        rounds = 1
        builder, selected = None, None
        with Path(path).open('rb') as stream:
            for prefix, event, value in ijson.parse(stream, use_float=True):
                if builder is not None:
                    builder.event(event, value)
                    if prefix != selected or event not in ('end_array', 'end_map'):
                        continue
                    prefix, value = selected, builder.value
                    builder = None
                elif prefix not in wanted:
                    continue
                elif event in ('start_array', 'start_map'):
                    builder, selected = ijson.common.ObjectBuilder(), prefix
                    builder.event(event, value)
                    continue
                elif event not in ('boolean', 'number', 'null'):
                    continue
                if prefix in indices:
                    index = indices[prefix]
                    add_vertices(won[index % 2], value, count)
                    indices[prefix] += 1
                    if prefix == 'shaves.item.attracted.item' and index % 2:
                        rounds += 1
                elif prefix == 'unresolved.item':
                    add_vertices(unresolved, (value,), count)
                elif prefix == 'complete':
                    complete = value
                elif prefix == 'parameters':
                    parameters = value
                elif prefix == 'metrics':
                    metrics = value
                elif prefix == 'trees.item':
                    try:
                        shapes.append(small_shape(value))
                    except ValueError:
                        shape_valid = False
        shape = shapes if save_reference is not None and shape_valid else None
    expected = load_winners(reference, game) if reference is not None else None
    check_partition(won, unresolved, count, expected)
    left = sum(byte.bit_count() for byte in unresolved)
    if complete != (left == 0):
        raise ValueError('Completeness disagrees with the unresolved vertex set')
    if save_reference is not None:
        if not complete:
            raise ValueError('Independent reference returned a partial result')
        save_winners(save_reference, won, game)
    k_name = 'k' if backend.startswith('PM') else 'K'
    pair = ([max(p[k_name] for p in parameters), parameters[0]['t']]
            if parameters and all(k_name in p for p in parameters) else None)
    timing = dict(local_solve_seconds=next(items('solve_seconds'))) if backend == 'zielonka' else {}
    return dict(**timing, outcome='solved' if complete else 'unsolved', rounds=rounds,
                final_pair=pair, parameters=parameters, unresolved=left,
                won=[sum(byte.bit_count() for byte in side) for side in won],
                winner_sha256=[winner_digest(bit_vertices(side)) for side in won] if complete else None,
                native_verification=True, independent_winner_check=expected is not None,
                reference_shape=shape, metrics=metrics)


def oink_times(log):
    solve = re.search(r'\bsolving took ([\d.]+) sec\.', log)
    total = re.search(r'total solving time: ([\d.]+) sec\.', log)
    return dict(oink_solve_seconds=float(solve[1]) if solve else None,
                oink_total_solve_seconds=float(total[1]) if total else None)


def reduce_oink(path, log, game, reference, save_reference=None):
    count = game['vertices']
    size = (count + 7) // 8
    won = [bytearray(size), bytearray(size)]
    with path.open() as stream:
        if stream.readline().strip() != f'paritysol {count};':
            raise ValueError('Oink did not return a complete solution')
        # Oink writes the solution in original, increasing vertex ID order.
        for index, line in enumerate(stream):
            fields = line.rstrip().removesuffix(';').split()
            if len(fields) not in (2, 3) or int(fields[0]) != index or fields[1] not in ('0', '1'):
                raise ValueError('Invalid Oink solution row')
            add_vertices(won[int(fields[1])], (index,), count)
    check_partition(won, bytes(size), count, load_winners(reference, game) if reference else None)
    if 'solution verified (' not in log:
        raise ValueError('Missing Oink strategy verification')
    if save_reference is not None:
        save_winners(save_reference, won, game)
    return dict(outcome='solved', final_pair=None, unresolved=0,
                won=[sum(byte.bit_count() for byte in side) for side in won],
                winner_sha256=[winner_digest(bit_vertices(side)) for side in won],
                native_verification=True, independent_winner_check=reference is not None)


def solver_command(request, plain):
    backend = request['backend']
    pm = backend.startswith('PM')
    name = 'pg2pmdot' if pm else 'pg2adot'
    binary = request['binaries'][name] if 'binaries' in request else Path(request['build_dir']) / name
    algorithm = ('strahler' if pm else 'lifting-sym' if backend.startswith('AD-sym')
                 else 'lifting' if backend.startswith('AD') else request.get('reference_algorithm', 'zielonka'))
    output = 'winners' if backend == 'zielonka' else 'json'
    command = [str(binary), '--format=' + output, '--stats', '--algorithm=' + algorithm]
    if backend.startswith('AD'):
        command += ['--max-host-leaves=' + str(2 * sys.maxsize + 1)]
    if request.get('order'):
        command += ['--search=' + request['order']]
    if request.get('pair'):
        k, t = request['pair']
        command += [f'--k={k}', f'--t={t}'] if pm else [f'--tree-k={k}', f'--tree-t={t}']
    if backend.endswith('+iter'):
        command += ['--iter-shave']
        if pm and request.get('pair'):
            command += ['--repeat-fixed']
    return [*command, str(plain)]


def failure_outcome(code, detail, oink):
    detail = detail.lower()
    # These certificate failures take precedence over the CLI's trailing errno diagnostic.
    if not oink and any(reason in detail for reason in (
            'certificate rejected:', 'symmetric separator violates its certificate bounds',
            'the even and odd dominions overlap', 'the universal hosts left vertices unresolved',
            'a nonempty c+ fibre has an empty child core')):
        return 'error'
    if not oink and 'verification failed:' in detail:
        detail = detail.split('verification failed:', 1)[1].partition('\n')[0]
    if code == -signal.SIGXFSZ or 'file too large' in detail:
        return 'output limit'
    if oink:
        if 'lace_task stack overflow' in detail:
            return 'oink stack'
        if code == 71 or 'std::bad_alloc' in detail or ('lace error:' in detail and 'allocate' in detail):
            return 'memory'
    elif code > 0 and ('allocat' in detail or 'out of memory' in detail):
        return 'memory'
    return 'error'


class Cancellation:
    requested = False

    def request(self, *_):
        self.requested = True

    def check(self):
        if self.requested:
            raise KeyboardInterrupt

    @contextmanager
    def handle_signals(self):
        with ExitStack() as handlers:
            if threading.current_thread() is threading.main_thread():
                for sig in (signal.SIGINT, signal.SIGTERM):
                    previous = signal.signal(sig, self.request)
                    handlers.callback(signal.signal, sig, previous)
            self.check()
            yield
            self.check()


def worker(request):
    """The worker and its native child share the declared memory/time boundary."""
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.platform.startswith('linux'):
        cap = request['memory_gib'] * 1024**3
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    resource.setrlimit(resource.RLIMIT_FSIZE, (2 * 1024**3, 2 * 1024**3))
    game, backend = request['game'], request['backend']
    oink = backend == 'zielonka@oink'
    env = dict(os.environ, STRAHLER_PM_BACKEND='simd', STRAHLER_BACKEND_REPORT='1')
    cache = Path(request['cache'])
    cache.mkdir(parents=True, exist_ok=True)
    stage_path = Path(request['stage_path'])
    stage_path.write_text('input')
    with tempfile.TemporaryDirectory(prefix='family-', dir=cache) as temporary:
        plain = Path(temporary) / 'game.pg'
        report = Path(temporary) / ('game.sol' if oink else 'report.json')
        opener = bz2.open if request['path'].endswith('.bz2') else open
        with opener(request['path'], 'rb') as source, plain.open('wb') as destination:
            shutil.copyfileobj(source, destination)
        stage_path.write_text('native solve and solution output' if oink else 'native solve and JSON output')
        started = perf_counter()
        if oink:
            # Keep the solve time even if the deadline falls during verification or reduction.
            log = cache / 'oink.log'
            command = [request['binaries']['oink'], *OINK_FLAGS, '--lace-deque', str(request['lace_deque']),
                       '-i', plain, '-o', report]
        else:
            command = solver_command(request, plain)
        # Defer termination during spawn until the worker owns a child it can reap.
        cancellation = Cancellation()
        signal.signal(signal.SIGTERM, cancellation.request)
        with (log if oink else report).open('wb') as output, subprocess.Popen(
                command, stdout=output, stderr=subprocess.STDOUT if oink else subprocess.PIPE, env=env) as native:
            try:
                signal.signal(signal.SIGTERM, signal.default_int_handler)
                cancellation.check()
                _, error = native.communicate()
            finally:
                if native.returncode is None:
                    native.kill()
                    native.wait()
        native_seconds = perf_counter() - started
        detail = log.read_text(errors='replace') if oink else error.decode(errors='replace')
        if native.returncode:
            outcome = failure_outcome(native.returncode, detail, oink)
            print(json.dumps(dict(outcome=outcome,
                                  returncode=native.returncode, detail=detail[-400:])))
            return
        stage_path.write_text('solution reduction and winner validation')
        if oink:
            require(re.search(r'initialized Lace with 1 workers\b', detail), 'Oink did not initialize one Lace worker')
            summary = reduce_oink(report, detail, game, request.get('reference'), request.get('save_reference'))
        else:
            summary = reduce_report(report, backend, game, request.get('reference'),
                                    request.get('save_reference'))
            if request.get('pair') and backend.endswith('+iter'):
                progress = re.findall(r'^iter-shave: rounds?=(\d+) shaved=(\d+)\b', detail, re.MULTILINE)
                require(progress and all(int(n) == i for i, (n, _) in enumerate(progress, 1)),
                        'Missing fixed shaving round statistics')
                summary.update(rounds=len(progress), round_progress=[int(count) for _, count in progress])
        if 'winner_check_recording' in request and summary['outcome'] == 'solved':
            if summary['winner_sha256'] != request['expected_winner_sha256']:
                raise ValueError(f"{game['id']} {backend}: no matching bundled winner digest")
            summary.update(independent_winner_check=True, winner_check_recording=request['winner_check_recording'])
        summary.update(native_cli_seconds=round(native_seconds, 3),
                       report_bytes=report.stat().st_size,
                       peak_rss_mib=round(max(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                                              resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss) /
                                          (1024 if sys.platform != 'darwin' else 1024**2), 2),
                       dispatch={name: detail.count(f'PM strahler backend {name}')
                                 for name in ('simd', 'scalar')} if backend.startswith('PM') else None)
        print(json.dumps(summary))


def measure(request, seconds, cancellation=None):
    """Reap the worker on cancellation or deadline, including its native solve."""
    cancellation = cancellation or Cancellation()
    cancellation.check()
    runner = request.get('worker_path') or pin_worker(Path(request['cache']) / 'workers')[0]
    started = perf_counter()
    with tempfile.TemporaryDirectory(prefix='stage-', dir=request['cache']) as temporary:
        stage_path = Path(temporary) / 'stage'
        request = dict(request, cache=temporary, stage_path=str(stage_path))
        process = subprocess.Popen([sys.executable, '-B', runner, 'worker'],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, start_new_session=True)
        try:
            payload = json.dumps(request)
            deadline = started + seconds
            while True:
                cancellation.check()
                try:
                    output, error = process.communicate(payload, timeout=min(0.2, deadline - perf_counter()))
                    break
                except subprocess.TimeoutExpired:
                    if perf_counter() >= deadline:
                        raise
                    payload = None
            if process.returncode == 0:
                result = json.loads(output)
            else:
                output_limit = process.returncode == -signal.SIGXFSZ or 'File too large' in error
                result = dict(outcome='output limit' if output_limit else 'memory' if 'MemoryError' in error else 'error',
                              returncode=process.returncode, detail=error[-400:])
        except subprocess.TimeoutExpired:
            result = dict(outcome='timeout')
        finally:
            if process.returncode is None and cancellation.requested:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.communicate(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
            if process.returncode is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
        cancellation.check()
        result['stage'] = stage_path.read_text() if stage_path.exists() else 'worker startup'
        if request['backend'] == 'zielonka@oink':
            log = Path(temporary) / 'oink.log'
            result.update(oink_times(log.read_text(errors='replace') if log.exists() else ''))
    if result['outcome'] == 'error':
        raise RuntimeError(f"{request['backend']} exited {result['returncode']}: {result.get('detail', '')}")
    return dict(seconds=round(perf_counter() - started, 3), timeout_seconds=seconds,
                memory_gib=request['memory_gib'], **result)


def measured_grid(measured, k_max, t_max, hints=()):
    """Prune only cells that cannot be new coordinatewise Pareto minima."""
    rows = {}
    for pair in [(1, 0), *hints]:
        k, t = pair
        if 1 <= k <= k_max and 0 <= t <= t_max and pair not in rows:
            rows[pair] = measured(k, t)
    while True:
        solved = [p for p, r in rows.items() if r['outcome'] == 'solved']
        pending = [(k, t) for k in range(1, k_max + 1) for t in range(t_max + 1)
                   if (k, t) not in rows and not any(a <= k and b <= t for a, b in solved)]
        if not pending:
            return
        pair = min(pending, key=lambda p: (not any(p[0] <= a and p[1] <= b for a, b in solved),
                                           p[0] * (p[1] + 1), p))
        rows[pair] = measured(*pair)


def print_plan(plan, saved=()):
    measured = {(r['game'], r['backend'], r['k'], r['t']): r['outcome'] for r in saved}
    print('game\tbackend\tpair\testimated_host_bytes\tdecision', flush=True)
    pending = 0
    for key, decision in plan.items():
        game, backend, k, t = key
        action = decision.get('outcome')
        if action == DOMINATED:
            src = decision['source']
            action += f" ({src['file']}#/{src['row']})"
            if decision.get('memory_preflight'):
                action += f', {MEMORY}'
        if action is None:
            action = f'checkpoint ({measured[key]})' if key in measured else 'run'
            pending += key not in measured
        print(f"{game}\t{backend}\t{k}:{t}\t{decision['estimated_host_bytes']}\t{action}", flush=True)
    print(f"{pending} of {len(plan)} cases to measure", flush=True)


def check_exclusion_kernel(doc):
    if (doc['family'] in ('nester', 'nester-mu') and any(t == 'tmax' for _, t in doc.get('pairs') or []) and
            any(b.startswith('PM') for b in doc['backends'])):
        stamp = doc.get('build_provenance', {}).get('pg2pmdot', {})
        require(pm_kernel(stamp) == doc.get('strpm_kernel') == 'canonical-prefix',
                'Nester PM exclusions require the audited canonical-prefix build')


def least_t(probe, t_max, monotone):
    """Report only bounds established by a verified solve or partial."""
    lower, upper = 0, None
    pending = list(range(t_max + 1))
    t = min(7, t_max) if monotone else 0
    while pending:
        pending.remove(t)
        outcome = probe(t)
        if outcome == 'solved':
            upper = t
            pending = [i for i in pending if i < t]
        elif outcome == 'unsolved':
            if monotone or t == lower:
                lower = t + 1
            if monotone:
                pending = [i for i in pending if i > t]
        else:
            require(outcome in (*RESOURCE_LIMITS, MEMORY), f'Invalid probe outcome: {outcome}')
            if monotone and upper is None and pending and pending[-1] > t:
                # A limit cannot discard the solving side. Look above it before refining below.
                t = next(i for i in pending if i > t)
                continue
        if pending:
            t = pending[len(pending) // 2] if monotone else pending[0]
    status = 'none' if lower > t_max else 'exact' if lower == upper else 'interval'
    return dict(status=status, lower=lower, upper=upper)


def min_t_cases(games, backends):
    for game in games:
        for backend in backends:
            caps = game['PM_k_max' if backend.startswith('PM') else 'AD_k_max']
            for k in range(1, max(caps) + 1):
                yield game, backend, k


def run(family, build_dir, seconds=None, memory_gib=2, jobs=2, output=None, *,
        orders=ORDERS, fixed=True, games=None, backends=None, pairs=None, oink=DEFAULT_OINK,
        lace_deque=DEFAULT_DEQUE, plan_only=False, min_t=False, first_solve=False, expected_build=None,
        cancellation=None, cabp_anchors=()):
    """Resume independent order/method/relation frontiers and declared fixed maps."""
    if seconds is None:
        seconds = 600 if family == 'cabp' else 60
    if backends is None:
        backends = FIXED_BACKENDS if pairs is not None or min_t else BACKENDS
    prefix = 'zielonka' if set(backends) <= set(BASELINES) else 'results'
    if min_t or pairs is not None:
        prefix = 'min-t' if min_t else 'pairs'
    output = (Path(output) if output else HERE / family / f'{prefix}-{seconds:g}s.json').resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    # Keep the lock inode stable across atomic checkpoint replacements and waiting collectors.
    cancellation = cancellation or Cancellation()
    with output.with_name(output.name + '.lock').open('a') as lock, cancellation.handle_signals():
        while True:
            cancellation.check()
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                sleep(0.1)
        return _run_locked(family, build_dir, seconds, memory_gib, jobs, output, orders, fixed,
                           games, backends, pairs, oink, lace_deque, plan_only, cancellation, min_t, first_solve,
                           expected_build, cabp_anchors)


def _run_locked(family, build_dir, seconds, memory_gib, jobs, output, orders, fixed,
                games, backends, pairs, oink, lace_deque, plan_only, cancellation, min_t, first_solve, expected_build,
                cabp_anchors):
    import ijson

    if not math.isfinite(seconds) or seconds <= 0 or memory_gib < 1 or jobs < 1 or not 1 <= lace_deque <= 2**31 - 1:
        raise ValueError('Use positive time, memory and worker limits')
    if min_t and (pairs is not None or not fixed or plan_only):
        raise ValueError('--min-t is a separate fixed-pair search')
    only_fixed = min_t or pairs is not None
    allowed = FIXED_BACKENDS if only_fixed else (*BACKENDS, *BASELINES)
    if not backends or len(set(backends)) != len(backends) or not set(backends) <= set(allowed):
        raise ValueError(f'Choose distinct backends from {allowed}')
    if pairs is not None and not pairs:
        raise ValueError('Specify at least one fixed pair')
    info = manifest(family, games)
    fixed_backends = [b for b in backends if b in FIXED_BACKENDS and (fixed or pairs is not None)]
    adaptive = [b for b in backends if b in BACKENDS and not only_fixed]
    baselines = [b for b in backends if b in BASELINES]
    if baselines:
        jobs = 1
    if not adaptive:
        orders = ()
    elif not orders or len(set(orders)) != len(orders) or not set(orders) <= set(SUPPORTED_ORDERS):
        raise ValueError('Choose distinct supported search orders')
    elif any(not backends_for_order(order, adaptive) for order in orders):
        raise ValueError('Skip-chain searches require a +iter backend')
    explicit = {(g['id'], b): requested_pairs(g, b, pairs)
                for g in info['games'] for b in fixed_backends if pairs is not None}
    if first_solve:
        require(pairs and len(explicit) == 1 and not plan_only, 'First-solve scan needs one game/backend')
    directory = HERE / family
    cache = (HERE.parent / '.cache/family-benchmarks').resolve()
    document = None
    if output.exists():
        document = json.loads(output.read_text())
        require(isinstance(document, dict), 'Invalid checkpoint')
    oink = Path(oink)
    use_oink = 'zielonka@oink' in baselines or ('zielonka' in baselines and oink.is_file())
    algorithm = ('zielonka@oink' if use_oink else None if baselines and not (adaptive or fixed_backends)
                 else info.get('reference_algorithm', 'zielonka'))
    tools = {name: Path(build_dir) / name for name in ['pg2adot', 'pg2pmdot']
             if name == 'pg2adot' or any(b.startswith('PM') for b in backends)}
    if use_oink:
        tools['oink'] = oink
    source_hashes = None
    if pairs is not None and not first_solve and family == 'nester-mu':
        # Pin the adaptive witnesses that existed when this exclusion run began.
        source_hashes = (document['witness_recording_sha256'] if document is not None else
                         mu_witness_sources(output.parent))
        require(isinstance(source_hashes, dict), 'Invalid witness recording hashes')

    binaries, stamps = {}, {}
    if plan_only:
        require(pairs is not None, '--plan-only requires explicit pairs')
    preview = plan_only and document is None
    for name, path in tools.items():
        if preview and (name != 'pg2pmdot' or not path.with_suffix('.provenance.json').is_file() or not path.is_file()):
            continue
        binaries[name], stamps[name] = pin_binary(path, cache / 'bin', name)
    plan = {}
    if pairs is not None and not first_solve:
        plan = pair_plan(directory, info['games'], explicit, memory_gib, source_hashes,
                         pm_stamp=stamps.get('pg2pmdot'), witness_dir=output.parent)
    if preview:
        print_plan(plan)
        return plan

    cache.mkdir(parents=True, exist_ok=True)
    fixtures = {g['id']: pin_file(directory / g['file'], cache / 'fixtures' / g['sha256'] / Path(g['file']).name,
                                  g['sha256'], 0o444) for g in info['games']}
    # Resume published CABP recordings with their original worker and planner stamp.
    pinned_sweep = document is not None and document.get('worker_bundle_sha256') == CABP_SWEEP_BUNDLE
    runner, bundle_hash = pin_worker(cache / 'workers', CABP_SWEEP_REVISION if pinned_sweep else None)
    if expected_build is not None:
        require(all(stamp == expected_build[name] for name, stamp in stamps.items()),
                'Pinned build changed since preflight')
    check_capabilities(binaries, backends, orders, fixed_backends, algorithm)
    metadata = dict(family=family, timeout_seconds=seconds, memory_gib=memory_gib, jobs=jobs,
                    reference_algorithm=algorithm, reference_timeout_seconds=seconds,
                    memory_cap_enforced=sys.platform.startswith('linux'), report_size_cap_gib=2,
                    python_version=platform.python_version(), source_commit=stamps['pg2adot']['source_commit'],
                    worker_bundle_sha256=bundle_hash, worker_sha256=sha256(runner),
                    pair_plan_sha256=sha256(runner.with_name('family_pair_plan.py')),
                    ijson_version=ijson.__version__,
                    machine=f'{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs',
                    fixture_sha256={g['id']: g['sha256'] for g in info['games']},
                    pinned_fixtures={gid: str(Path(path).relative_to(cache)) for gid, path in fixtures.items()},
                    build_provenance=stamps, binary_sha256={name: stamp['sha256'] for name, stamp in stamps.items()},
                    version=subprocess.check_output([binaries['pg2adot'], '--version'], text=True).strip(),
                    pm_algorithm='strahler', requested_pm_backend='simd',
                    lifting_backends={'STRAHLER_AD_BACKEND': os.environ.get('STRAHLER_AD_BACKEND', 'auto'),
                                      'STRAHLER_PM_BACKEND': 'simd'},
                    timing='End-to-end worker including decompression, solve, verification, output and winner checks. Local Zielonka uses verified winner-only JSON. local_solve_seconds times the decomposition before verification.',
                    games=[g['id'] for g in info['games']], orders=list(orders), backends=list(backends),
                    fixed_backends=fixed_backends, pairs=[list(p) for p in pairs] if pairs is not None else None,
                    strpm_kernel=pm_kernel(stamps.get('pg2pmdot', {})))
    check_exclusion_kernel(metadata)
    bundled_references = {g['id']: g['bitset_sha256'] for g in info['games'] if 'bitset_file' in g}
    if bundled_references:
        metadata['bundled_reference_sha256'] = bundled_references
    if source_hashes is not None:
        metadata['witness_recording_sha256'] = source_hashes
    if cabp_anchors:
        metadata['frontier_anchor_sha256'] = {CABP_ANCHORS[size]: sha256(output.parent / CABP_ANCHORS[size])
                                             for size in cabp_anchors}
    stops = anchor_stops(info, metadata, directory, output.parent)
    if min_t:
        metadata.update(min_t=True, min_t_search='threshold-7')
    if first_solve:
        metadata['first_solve'] = True
    if baselines:
        metadata['baseline_concurrency'] = BASELINE_CONCURRENCY
    digests = {}
    if use_oink:
        metadata.update(oink_git_commit=stamps['oink']['source_commit'], oink_lace_commit=stamps['oink']['lace_commit'],
                        oink_flags=[*OINK_FLAGS, '--lace-deque', str(lace_deque)])
        digests = bundled_winner_digests(family)
    if document is not None:
        if (family == 'cabp' and not any(g.get('generated') for g in info['games'])
                and document.get('worker_bundle_sha256') == SHIPPED_CABP_WORKER[0]):
            metadata['worker_bundle_sha256'], metadata['worker_sha256'] = SHIPPED_CABP_WORKER
            metadata['pair_plan_sha256'] = SHIPPED_CABP_PLAN
        require(bool(document.get('first_solve')) == first_solve, 'Resume mismatch: first_solve')
        require(bool(document.get('min_t')) == min_t, 'Resume mismatch: min_t')
        require(document.get('frontier_anchor_sha256') == metadata.get('frontier_anchor_sha256'),
                'Resume mismatch: frontier anchors')
        for key, value in metadata.items():
            require(key in document and document[key] == value, f'Resume mismatch: {key}')
        validate_document(info, document, directory, plan, digests, stops)
    else:
        document = dict(metadata, recorded_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                        complete=False, references=[], rows=[], fixed_rows=[], followup_rows=[])

    if plan:
        print_plan(plan, document['fixed_rows'])
    if plan_only:
        return plan
    if document['complete']:
        return document
    if metadata['worker_bundle_sha256'] != bundle_hash:
        original = cache / 'workers' / metadata['worker_bundle_sha256']
        if not original.is_dir():
            pin_worker(original.parent, SHIPPED_CABP_REVISION)
        require(worker_digest(original) == original.name, f'Corrupt pinned worker bundle: {original}')
        runner = original / WORKER_FILES[0]

    def checkpoint():
        with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
            temporary = Path(tmp) / output.name
            temporary.write_text(json.dumps(document, indent=1) + '\n')
            temporary.replace(output)

    existing = {(r['game'], r['backend'], r['k'], r['t']) for r in document['fixed_rows']}
    for (game_id, backend, k, t), decision in plan.items():
        if 'outcome' in decision and (game_id, backend, k, t) not in existing:
            document['fixed_rows'].append(dict(game=game_id, backend=backend, order=None, k=k, t=t,
                                               timeout_seconds=seconds, memory_gib=memory_gib, **decision))
    if plan:
        checkpoint()
    references = {r['game']: r for r in document['references']}
    reference_dir = directory / 'references'
    reference_dir.mkdir(exist_ok=True)
    for game in info['games']:
        if not algorithm or game['id'] in references or (plan and not any(
                key[0] == game['id'] and 'outcome' not in decision for key, decision in plan.items())):
            continue
        # This attempt owns only its temporary path. A timeout cannot remove
        # another recording's successful reference, even with a new --output.
        with tempfile.TemporaryDirectory(prefix='reference-', dir=cache) as temporary:
            pending = Path(temporary) / 'winners.gz'
            request = dict(game=game, path=fixtures[game['id']],
                           backend='zielonka@oink' if use_oink else 'reference', binaries=binaries,
                           lace_deque=lace_deque, memory_gib=memory_gib,
                           reference_algorithm=metadata['reference_algorithm'],
                           cache=str(cache), worker_path=str(runner), save_reference=str(pending))
            if 'bitset_file' in game:
                request['reference'] = str(directory / game['bitset_file'])
            if use_oink and game['id'] in digests:
                citation, digest = digests[game['id']]
                request.update(winner_check_recording=citation, expected_winner_sha256=digest)
            result = dict(game=game['id'], **measure(request, seconds, cancellation))
            if result['outcome'] == 'solved':
                saved, digest = publish_winners(pending, reference_dir)
                result.update(bitset_file=str(saved.relative_to(directory)), bitset_sha256=digest)
        references[game['id']] = result
        document['references'].append(result)
        checkpoint()
        print(f"{game['id']} reference: {result['outcome']}, {result['seconds']:.2f} s", flush=True)

    rows = {(r['game'], r['backend'], r['order']): r for r in document['rows']}
    fixed = {(r['game'], r['backend'], r['k'], r['t']): r for r in document['fixed_rows']}
    followups = {(r['game'], r['backend'], r['k'], r['t']): r for r in document.get('followup_rows', [])}

    def measured(game, backend, order=None, pair=None, followup=False):
        cancellation.check()
        key = (game['id'], backend, order) if pair is None else (game['id'], backend, *pair)
        target = followups if followup else rows if pair is None else fixed
        if key not in target:
            reference = references.get(game['id'], {})
            decision = memory_plan(game, backend, *pair, memory_gib) if min_t or first_solve else plan.get(key, {})
            if decision.get('outcome') == MEMORY:
                summary = dict(timeout_seconds=seconds, memory_gib=memory_gib)
            elif backend == 'zielonka@oink':
                # The verified, timed Oink reference is also its baseline measurement.
                summary = {k: v for k, v in reference.items() if k not in ('game', 'bitset_file', 'bitset_sha256')}
            else:
                live = reference.get('outcome') == 'solved' and (backend != 'zielonka' or use_oink)
                truth = reference['bitset_file'] if live else game.get('bitset_file')
                request = dict(game=game, path=fixtures[game['id']], backend=backend,
                               order=order, pair=pair, binaries=binaries, memory_gib=memory_gib, cache=str(cache),
                               worker_path=str(runner),
                               reference=str(directory / truth) if truth else None)
                summary = measure(request, seconds, cancellation)
                if truth and backend == 'zielonka' and summary['outcome'] == 'solved':
                    summary['winner_check_source'] = 'zielonka@oink' if live else truth
            result = dict(game=game['id'], backend=backend, order=order, **summary)
            if pair is not None:
                result.update(k=pair[0], t=pair[1], **decision)
                validate_fixed_row(result, game, rectangle=not only_fixed and not followup)
            with _lock:
                target[key] = result
                document.setdefault('followup_rows' if followup else 'rows' if pair is None else 'fixed_rows', []).append(result)
                checkpoint()
            suffix = f' {order or pair}' if order or pair else ''
            print(f"{game['id']} {backend}{suffix}: {result['outcome']}" +
                  (f", {result['seconds']:.2f} s" if 'seconds' in result else ''), flush=True)
        return target[key]

    def frontier(series, backend, order):
        stopped = stops.get((backend, order))
        for game in sorted((g for g in info['games'] if g['series'] == series), key=lambda g: g['parameter']):
            cancellation.check()
            key = game['id'], backend, order
            if stopped is not None:
                if key not in rows:
                    result = dict(game=game['id'], backend=backend, order=order,
                                  outcome='not measured', frontier=stopped,
                                  timeout_seconds=seconds, memory_gib=memory_gib)
                    with _lock:
                        rows[key] = result
                        document['rows'].append(result)
                        checkpoint()
                continue
            row = measured(game, backend, order)
            if row['outcome'] != 'solved':
                stopped = game['id']

    def finish(futures):
        try:
            for future in as_completed(futures):
                future.result()
        except BaseException:
            cancellation.request()
            for future in futures:
                future.cancel()
            raise

    def search(game, backend, k):
        bounds = least_t(lambda t: measured(game, backend, pair=(k, t))['outcome'], game['t_max'],
                         not backend.startswith('PM') or metadata['strpm_kernel'] == 'canonical-prefix')
        print(f"{game['id']} {backend} k={k}: {bounds}", flush=True)
        return dict(game=game['id'], backend=backend, k=k, **bounds)

    with ThreadPoolExecutor(jobs) as pool:
        futures = [pool.submit(frontier, series, backend, order)
                   for order in orders for series in sorted({g['series'] for g in info['games']})
                   for backend in backends_for_order(order, adaptive)]
        futures.extend(pool.submit(measured, game, backend)
                       for game in info['games'] for backend in baselines)
        finish(futures)
        futures = []
        for game in info['games']:
            if min_t:
                futures.extend(pool.submit(search, *case) for case in min_t_cases([game], fixed_backends))
                continue
            if pairs is None and not game.get('fixed_map'):
                continue
            for backend in fixed_backends:
                if first_solve:
                    for pair in explicit[game['id'], backend]:
                        if measured(game, backend, pair=pair)['outcome'] == 'solved':
                            break
                    continue
                if pairs is not None:
                    futures.extend(pool.submit(measured, game, backend, pair=pair)
                                   for pair in explicit[game['id'], backend])
                    continue
                k_max = min(max(game['PM_k_max'] if backend.startswith('PM') else game['AD_k_max']),
                            game.get('fixed_k_max', sys.maxsize))
                t_max = game['fixed_t_max']
                futures.append(pool.submit(measured_grid,
                                           lambda k, t, g=game, b=backend: measured(g, b, pair=(k, t)),
                                           k_max, t_max))
        finish(futures)
        if min_t:
            document['min_t_bounds'] = [f.result() for f in futures]
        # A small declared box may contain no plain-PM solve. A separate
        # targeted rerun supplies fixed-host evidence without claiming minima.
        for game in info['games']:
            if only_fixed or 'PM' not in fixed_backends or not game.get('fixed_map') or any(r['game'] == game['id'] and r['backend'] == 'PM' and
                                               r['outcome'] == 'solved' for r in fixed.values()):
                continue
            candidates = [r for r in rows.values() if (r['game'], r['backend'], r['outcome']) ==
                          (game['id'], 'PM', 'solved')]
            if candidates:
                candidate = min(candidates, key=lambda r: r['seconds'])
                measured(game, 'PM', pair=tuple(candidate['final_pair']), followup=True)
        if not only_fixed and 'PM' in fixed_backends:
            document['followup_policy'] = 'Freshly repeat the fastest successful plain-PM adaptive pair for each mapped case without a fixed solve; these probes do not establish Pareto minimality.'
    cancellation.check()
    document['complete'] = True
    validate_document(info, document, directory, plan, digests, stops)
    checkpoint()
    return document


def valid_time(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def validate_result(row, game, allowed, reference_backend=None):
    outcome = row['outcome']
    backend = reference_backend or row['backend']
    require(outcome in allowed, f"Unexpected outcome {outcome} for {game['id']}")
    elapsed = row.get('seconds')
    if outcome in ('not measured', MEMORY, DOMINATED):
        require('seconds' not in row, 'Skipped row has a measured time')
    else:
        require(valid_time(elapsed), 'Invalid elapsed time')
    if outcome == 'timeout':
        require(elapsed >= round(row['timeout_seconds'], 3), 'Timeout shorter than the recorded deadline')
    oink = backend == 'zielonka@oink'
    solve, total = row.get('oink_solve_seconds'), row.get('oink_total_solve_seconds')
    if oink:
        require((solve is None or valid_time(solve) and round(solve, 3) <= elapsed) and
                (total is None or valid_time(total) and solve is not None and solve <= total and round(total, 3) <= elapsed),
                'Invalid Oink solver timings')
    else:
        require(solve is None and total is None, 'Unexpected Oink solver timings')
    if outcome not in ('solved', 'unsolved'):
        require(not any(row.get(k) is not None for k in ('unresolved', 'won', 'final_pair', 'parameters',
                                                         'winner_sha256', 'winner_check_source', 'winner_check_recording',
                                                         'rounds', 'round_progress', 'native_cli_seconds', 'local_solve_seconds'))
                and not row.get('native_verification') and not row.get('independent_winner_check'),
                'Unmeasured or limited row claims a result')
        return
    native = row.get('native_cli_seconds')
    require(valid_time(native) and native <= elapsed, 'Invalid native CLI time')
    if oink:
        require(total is not None and round(total, 3) <= native, 'Missing or invalid Oink solver timings')
        require('rounds' not in row, 'Unexpected Oink round count')
    else:
        require(type(row.get('rounds')) is int and row['rounds'] > 0, 'Invalid round count')
    won, left = row.get('won'), row.get('unresolved')
    require(isinstance(won, list) and len(won) == 2 and all(type(n) is int and n >= 0 for n in [*won, left])
            and sum(won) + left == game['vertices'] and (left == 0) == (outcome == 'solved'),
            'Winner counts disagree with the outcome or unresolved count')
    require(row.get('native_verification') is True and type(row.get('independent_winner_check')) is bool,
            'Invalid verification fields')
    digest = row['winner_sha256']
    require((outcome == 'unsolved' and digest is None) or
            (outcome == 'solved' and isinstance(digest, list) and len(digest) == 2
             and all(re.fullmatch('[a-f0-9]{64}', value) for value in digest)), 'Invalid winner digest')
    if backend.startswith('PM'):
        dispatch = row['dispatch']
        require(set(dispatch) == {'simd', 'scalar'} and all(type(n) is int and n >= 0 for n in dispatch.values())
                and sum(dispatch.values()) > 0, 'Missing PM dispatch')


def validate_host(row, game, k, t):
    pm = row['backend'].startswith('PM')
    caps = game['PM_k_max' if pm else 'AD_k_max']
    require(type(k) is int and type(t) is int and 1 <= k <= max(caps) and 0 <= t <= game['t_max'],
            'Pair outside manifest bounds')
    if row['outcome'] in ('solved', 'unsolved'):
        require(row['final_pair'] == [k, t] and len(row['parameters']) == 2, 'Invalid effective pair')
        for player, params in enumerate(row['parameters']):
            require(params['t'] == t and params['k' if pm else 'K'] == min(k, caps[player]) and
                    params['depth' if pm else 'H'] == game['PM_depth' if pm else 'AD_height'][player],
                    'Effective host parameters disagree with the requested pair')


def validate_fixed_row(row, game, rectangle=True, require_progress=True):
    require(row['backend'] in FIXED_BACKENDS and row.get('order') is None, 'Invalid fixed backend or order')
    validate_result(row, game, ('solved', 'unsolved', *RESOURCE_LIMITS, DOMINATED, MEMORY))
    validate_host(row, game, row['k'], row['t'])
    if not row['backend'].endswith('+iter') and row['outcome'] in ('solved', 'unsolved'):
        require(row['rounds'] == 1 and 'round_progress' not in row,
                'Plain fixed rows require one round and no round_progress')
    if row['backend'].endswith('+iter') and row['outcome'] in ('solved', 'unsolved') and require_progress:
        progress = row.get('round_progress')
        require(isinstance(progress, list) and len(progress) == row['rounds'] and
                all(type(n) is int and n >= 0 for n in progress) and all(progress[:-1]) and
                sum(progress) == sum(row['won']) and (progress[-1] == 0) == (row['outcome'] == 'unsolved'),
                'Invalid fixed shaving progress or missing terminal round')
    require(not rectangle or (game.get('fixed_map') and row['t'] <= game['fixed_t_max'] and
                              row['k'] <= game.get('fixed_k_max', sys.maxsize)), 'Pair outside mapped rectangle')


def indexed(rows, fields):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        require(key not in result, f'Duplicate checkpoint row: {key}')
        result[key] = row
    return result


def comparison_result(head, old):
    if head is None:
        return 'open: no fixed HEAD witness'
    old_solve = next((row for row in old if row['outcome'] == 'solved'), None)
    if old_solve is not None:
        if any(row['outcome'] != 'unsolved' for row in old if row['t'] < old_solve['t']):
            return 'open: old solve with a smaller old budget unresolved'
        return 'old also solves at or below the HEAD witness'
    if [r['t'] for r in old] == list(range(head['t'] + 1)) and all(r['outcome'] == 'unsolved' for r in old):
        return 'strict decrease'
    return 'open: incomplete old evidence'


def anchor_stops(info, doc, directory, recording_dir):
    sources = doc.get('frontier_anchor_sha256')
    if sources is None:
        return {}
    require(doc['family'] == 'cabp' and sources and set(sources) <= set(CABP_ANCHORS.values()) and
            all(g.get('generated') and g['series'] == 'strong-bisim' for g in info['games']),
            'Invalid CABP frontier anchors')
    shipped = manifest('cabp')
    stops = {}
    for size, name in CABP_ANCHORS.items():
        if name not in sources:
            continue
        raw = (recording_dir / name).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == sources[name], f'Frontier anchor checksum mismatch: {name}')
        anchor = json.loads(raw)
        games = [g for g in shipped['games'] if g['data_size'] == size]
        require(anchor['complete'] is True and anchor['games'] == [g['id'] for g in games]
                and anchor['fixed_backends'] == [] and anchor['pairs'] is None
                and (anchor['worker_bundle_sha256'], anchor['worker_sha256']) in (
                    (doc['worker_bundle_sha256'], doc['worker_sha256']), SHIPPED_CABP_WORKER)
                and all(anchor[key] == doc[key] for key in (
                    'family', 'build_provenance', 'orders', 'backends', 'timeout_seconds', 'memory_gib', 'jobs',
                    'lifting_backends', 'reference_algorithm', 'reference_timeout_seconds', 'memory_cap_enforced',
                    'report_size_cap_gib', 'pair_plan_sha256', 'machine', 'ijson_version', 'python_version')),
                f'Incompatible frontier anchor: {name}')
        validate_document(dict(shipped, games=games), anchor, directory, {}, {})
        strong, = (g['id'] for g in games if g['series'] == 'strong-bisim')
        for row in anchor['rows']:
            if row['game'] == strong and row['outcome'] != 'solved':
                stops.setdefault((row['backend'], row['order']), strong)
    return stops


def validate_document(info, doc, directory, plan, digests, stops=None):
    games = {g['id']: g for g in info['games']}
    complete = doc['complete']
    require(type(complete) is bool and doc['pm_algorithm'] == 'strahler' and
            doc['fixture_sha256'] == {g['id']: g['sha256'] for g in games.values()}, 'Invalid recording metadata')
    require(doc.get('bundled_reference_sha256', {}) ==
            {gid: g['bitset_sha256'] for gid, g in games.items() if 'bitset_file' in g}, 'Bundled reference SHA mismatch')
    require(math.isfinite(doc['timeout_seconds']) and doc['timeout_seconds'] > 0 and doc['memory_gib'] >= 1
            and doc['jobs'] >= 1, 'Invalid recording limits')
    orders, backends = doc.get('orders', ORDERS), doc.get('backends', BACKENDS)
    fixed, pairs = doc.get('fixed_backends', FIXED_BACKENDS), doc.get('pairs')
    min_t = doc.get('min_t', False)
    adaptive = [b for b in backends if b in BACKENDS and pairs is None and not min_t]
    baselines = set(backends) & set(BASELINES)
    require(backends and len(set(backends)) == len(backends) and set(backends) <= set((*BACKENDS, *BASELINES))
            and set(fixed) <= set(FIXED_BACKENDS) & set(backends) and len(set(fixed)) == len(fixed)
            and bool(orders) == bool(adaptive) and len(set(orders)) == len(orders)
            and set(orders) <= set(SUPPORTED_ORDERS) and all(backends_for_order(o, adaptive) for o in orders),
            'Invalid methods or orders')
    algorithm = doc.get('reference_algorithm', 'zielonka')
    require(algorithm == info.get('reference_algorithm', 'zielonka') or
            (bool(baselines) and algorithm in (None, 'zielonka@oink')), 'Invalid reference algorithm')
    modern = 'build_provenance' in doc
    bundled = 'worker_bundle_sha256' in doc
    if bundled:
        require(re.fullmatch('[a-f0-9]{64}', doc['worker_bundle_sha256']), 'Invalid worker bundle hash')
        require(not baselines or (doc['jobs'] == 1 and doc['baseline_concurrency'] == BASELINE_CONCURRENCY),
                'Invalid baseline concurrency policy')
    check_exclusion_kernel(doc)
    if modern:
        stamps = doc['build_provenance']
        require({name: stamp['sha256'] for name, stamp in stamps.items()} == doc['binary_sha256'] and
                all(re.fullmatch('[a-f0-9]{64}', stamp['sha256']) and
                    re.fullmatch('[a-f0-9]{64}', stamp['patch_sha256']) and
                    re.fullmatch('[a-f0-9]{40}', stamp['source_commit']) for stamp in stamps.values()) and
                doc['source_commit'] == stamps['pg2adot']['source_commit'], 'Invalid build provenance')
    if algorithm == 'zielonka@oink':
        stamp = doc['build_provenance']['oink']
        require(doc['oink_git_commit'] == stamp['source_commit'] and doc['oink_lace_commit'] == stamp['lace_commit']
                and re.fullmatch('[a-f0-9]{40}', stamp['lace_commit']) and
                doc['oink_flags'][:-1] == [*OINK_FLAGS, '--lace-deque'] and
                0 < int(doc['oink_flags'][-1]) < 2**31, 'Invalid Oink provenance or flags')

    refs = indexed(doc['references'], ('game',))
    expected_refs = {(gid,) for gid in games if algorithm and
                     (not plan or any(key[0] == gid and 'outcome' not in decision for key, decision in plan.items()))}
    rows = indexed(doc['rows'], ('game', 'backend', 'order'))
    expected_rows = {(gid, b, order) for gid in games for order in orders for b in backends_for_order(order, adaptive)}
    expected_rows.update((gid, b, None) for gid in games for b in baselines)
    cells = indexed(doc['fixed_rows'], ('game', 'backend', 'k', 't'))
    followups = indexed(doc.get('followup_rows', []), ('game', 'backend', 'k', 't'))
    for actual, expected in [(refs, expected_refs), (rows, expected_rows)]:
        require(set(actual) <= expected and (not complete or set(actual) == expected), 'Unexpected or missing cases')
    if pairs is not None:
        expected = {(gid, b, k, t) for gid, game in games.items() for b in fixed
                    for k, t in requested_pairs(game, b, pairs)}
        if doc.get('first_solve'):
            require(len(games) == len(backends) == 1, 'Invalid first-solve scan')
            ordered = sorted(expected)
            seen = sorted(cells)
            require(seen == ordered[:len(seen)] and all(cells[key]['outcome'] != 'solved' for key in seen[:-1]),
                    'Out-of-order first-solve scan')
            if seen and cells[seen[-1]]['outcome'] == 'solved':
                expected = set(seen)
        require(pairs and set(backends) == set(fixed) and not followups and set(cells) <= expected and
                (not complete or set(cells) == expected), 'Unexpected or missing requested pair')
    if min_t:
        require(min_t is True and pairs is None and set(backends) == set(fixed) and not followups,
                'Invalid min-t configuration')
        require(doc.get('min_t_search', 'threshold-7') == 'threshold-7', 'Unknown min-t search policy')
        pm_stamp = doc['build_provenance'].get('pg2pmdot', {})
        require(doc['strpm_kernel'] == pm_kernel(pm_stamp),
                'Min-t kernel disagrees with build provenance')
        visited, summaries = set(), []
        for game, backend, k in min_t_cases(games.values(), fixed):
            def replay(t):
                key = (game['id'], backend, k, t)
                # Round-one recordings used a different probe order. Check their evidence directly.
                if 'min_t_search' not in doc and key not in cells:
                    return 'timeout'
                row = cells[key]
                visited.add(key)
                return row['outcome']
            try:
                result = least_t(replay, game['t_max'],
                                 not backend.startswith('PM') or doc['strpm_kernel'] == 'canonical-prefix')
            except KeyError:
                require(not complete, 'Missing min-t probe')
            else:
                summaries.append(dict(game=game['id'], backend=backend, k=k, **result))
        require(('min_t_search' not in doc or visited == set(cells)) and (not complete or summaries == doc.get('min_t_bounds')),
                'Unexpected min-t probe or interval')

    for (gid,), row in refs.items():
        game = games[gid]
        oink = algorithm == 'zielonka@oink'
        validate_result(row, game, ('solved', *RESOURCE_LIMITS, *(('oink stack',) if oink else ())),
                        'zielonka@oink' if oink else 'reference')
        if row['outcome'] == 'solved':
            saved = directory / row['bitset_file']
            require(sha256(saved) == row['bitset_sha256'], 'Checkpoint reference checksum mismatch')
            won = load_winners(saved, game)
            check_partition(won, bytes((game['vertices'] + 7) // 8), game['vertices'])
            require([sum(b.bit_count() for b in side) for side in won] == row['won'] and
                    [winner_digest(bit_vertices(side)) for side in won] == row['winner_sha256'], 'Reference bitset mismatch')
            oracle = digests.get(gid) if algorithm == 'zielonka@oink' else None
            if 'bitset_file' in game:
                require(won == load_winners(directory / game['bitset_file'], game), 'Bundled reference mismatch')
            require(row['independent_winner_check'] == bool(oracle or game.get('bitset_file')) and
                    (not oracle or (row['winner_check_recording'], row['winner_sha256']) == oracle),
                    'Incorrect reference winner check')

    for group, followup in ((cells, False), (followups, True)):
        for key, row in group.items():
            gid, backend, k, t = key
            require(gid in games and backend in fixed, 'Unrequested fixed case')
            validate_fixed_row(row, games[gid], rectangle=pairs is None and not min_t and not followup,
                               require_progress=bundled or (modern and row['outcome'] == 'unsolved'))
            decision = (memory_plan(games[gid], backend, k, t, doc['memory_gib'])
                        if doc.get('min_t_search') or doc.get('first_solve') else plan.get(key, {}))
            if followup:
                require(backend == 'PM' and games[gid].get('fixed_map') and any(
                    r['game'] == gid and r['backend'] == backend and r.get('final_pair') == [k, t]
                    and r['outcome'] == 'solved' for r in rows.values()), 'Invalid followup pair')
            require(row.get('estimated_host_bytes') == decision.get('estimated_host_bytes') and
                    row.get('source') == decision.get('source') and
                    row.get('memory_preflight') == decision.get('memory_preflight') and
                    (row['outcome'] if row['outcome'] in (MEMORY, DOMINATED) else None) == decision.get('outcome'),
                    f'Incorrect preflight decision for {key}')

    for (gid, backend, order), row in rows.items():
        allowed = ('solved', *RESOURCE_LIMITS)
        if backend == 'zielonka@oink':
            allowed += ('oink stack',)
            if algorithm == 'zielonka@oink':
                ref = refs[gid,]
                require(row == dict(game=gid, backend=backend, order=None, **{
                    k: v for k, v in ref.items() if k not in ('game', 'bitset_file', 'bitset_sha256')}),
                    'Oink baseline differs from its measured reference')
        elif backend not in BASELINES:
            allowed += ('unsolved', 'not measured')
            if row['outcome'] in ('solved', 'unsolved'):
                validate_host(row, games[gid], *row['final_pair'])
        validate_result(row, games[gid], allowed)
        if backend == 'zielonka' and modern and row['outcome'] == 'solved':
            local = row.get('local_solve_seconds')
            require(valid_time(local) and local <= row['native_cli_seconds'] + 0.0005, 'Invalid local solver time')

    fallback = {}
    for gid, game in games.items():
        if 'bitset_file' in game and refs.get((gid,), {}).get('outcome') != 'solved':
            won = load_winners(directory / game['bitset_file'], game)
            fallback[gid] = dict(won=game['won_even_odd'], winner_sha256=[winner_digest(bit_vertices(s)) for s in won])
    for group in (refs, rows, cells, followups):
        for row in group.values():
            gid = row['game']
            require(row['timeout_seconds'] == doc['timeout_seconds'] and row['memory_gib'] == doc['memory_gib'],
                    'Row limits differ from the recording')
            if group is refs or row['outcome'] in ('not measured', MEMORY, DOMINATED):
                continue
            require(not algorithm or (gid,) in refs, 'Missing reference attempt for measured row')
            if row['outcome'] not in ('solved', 'unsolved'):
                continue
            ref = refs.get((gid,), {})
            live = ref.get('outcome') == 'solved'
            truth = ref if live else fallback.get(gid)
            if truth:
                require(all(count <= count_limit for count, count_limit in zip(row['won'], truth['won'])),
                        'Certified win count exceeds the reference')
                if row['outcome'] == 'solved':
                    require(row['winner_sha256'] == truth['winner_sha256'] and row['won'] == truth['won'], 'Winner mismatch')
            if algorithm == 'zielonka@oink' and row['backend'] == 'zielonka@oink':
                continue
            verified = bool(truth)
            if row['backend'] == 'zielonka':
                source = 'zielonka@oink' if live and algorithm == 'zielonka@oink' else games[gid].get('bitset_file')
                require(row.get('winner_check_source') == source, 'Incorrect local Zielonka oracle')
                verified = bool(source)
            require(row['independent_winner_check'] is verified, 'Incorrect independent winner check')

    for order in orders:
        for backend in backends_for_order(order, adaptive):
            for series in {g['series'] for g in games.values()}:
                stopped = (stops or {}).get((backend, order))
                gap = False
                for game in sorted((g for g in games.values() if g['series'] == series), key=lambda g: g['parameter']):
                    row = rows.get((game['id'], backend, order))
                    if row is None:
                        gap = True
                        continue
                    require(not gap and row.get('frontier') == stopped and
                            (row['outcome'] == 'not measured') == bool(stopped), 'Invalid adaptive frontier')
                    if stopped is None and row['outcome'] != 'solved':
                        stopped = game['id']
    if complete and pairs is None and not min_t:
        for gid, game in games.items():
            for backend in fixed if game.get('fixed_map') else ():
                k_max = min(max(game['PM_k_max' if backend.startswith('PM') else 'AD_k_max']),
                            game.get('fixed_k_max', sys.maxsize))
                solved = [(k, t) for (g, b, k, t), r in cells.items() if (g, b) == (gid, backend)
                          and r['outcome'] == 'solved']
                require(all((gid, backend, k, t) in cells or any(a <= k and b <= t for a, b in solved)
                            for k in range(1, k_max + 1) for t in range(game['fixed_t_max'] + 1)),
                        'Incomplete fixed map')
    for gid in games:
        winners = {tuple(r['winner_sha256']) for group in (rows, cells, followups) for r in group.values()
                   if r['game'] == gid and r['outcome'] == 'solved'}
        require(len(winners) <= 1, 'Solvers disagree')


def recorded(family, path=None, *, optional=False):
    directory = HERE / family
    source = Path(path) if path else directory / 'results-60s.json'
    try:
        doc = json.loads(source.read_bytes())
    except FileNotFoundError:
        if optional:
            return None
        raise
    if optional and doc['complete'] is False:
        return None
    require(doc['complete'] is True and doc['family'] == family, 'Incomplete or wrong-family recording')
    info = manifest(family, doc.get('games'))
    plan = {}
    if doc.get('pairs') and not doc.get('first_solve') and ('pair_plan_sha256' in doc or family == 'nester-mu'):
        explicit = {(g['id'], b): requested_pairs(g, b, doc['pairs']) for g in info['games'] for b in doc['backends']}
        sources = None
        if family == 'nester-mu':
            sources = doc['witness_recording_sha256']
            require(isinstance(sources, dict), 'Invalid witness recording hashes')
        plan = pair_plan(directory, info['games'], explicit, doc['memory_gib'], sources,
                         pm_stamp=doc.get('build_provenance', {}).get('pg2pmdot'), witness_dir=source.parent)
    digests = bundled_winner_digests(family) if doc.get('reference_algorithm') == 'zielonka@oink' else {}
    validate_document(info, doc, directory, plan, digests, anchor_stops(info, doc, directory, source.parent))
    return info, doc


def bundled_winner_digests(family):
    """Use a fixture-checked, verified row and identify its immutable recording."""
    if family == 'nester-mu':
        # This family starts with fixture-bound bitsets and collects fresh references on launch.
        return {}
    name = 'table-orders-canonical-60s.json' if family == 'nester' else 'results-60s.json'
    path = HERE / family / name
    _, checked = recorded(family, path)
    digest = sha256(path)
    sources = {}
    for group in ('references', 'rows'):
        for index, row in enumerate(checked[group]):
            if row['outcome'] == 'solved' and row['game'] not in sources:
                sources[row['game']] = (dict(file=name, sha256=digest, row=f'{group}/{index}'), row['winner_sha256'])
    return sources


def result_text(row):
    if row['outcome'] == 'solved':
        if row.get('backend') in BASELINES:
            return f"{row['seconds']:.2f} s"
        return f"{tuple(row['final_pair'])}, {row['seconds']:.2f} s"
    if row['outcome'] == 'not measured':
        return 'beyond measured frontier'
    if row['outcome'] == 'memory':
        return f"{row['memory_gib']} GiB limit"
    if row['outcome'] == 'output limit':
        return '2 GiB report limit'
    if row['outcome'] == 'unsolved':
        return f"partial, {row['seconds']:.2f} s"
    return f"{row['outcome']} ({row['timeout_seconds']:g} s cap)"


def fixed_maps(info, document, *, full_caps=False):
    grids, summary = [], []
    for game in info['games']:
        if not game.get('fixed_map'):
            continue
        for backend in FIXED_BACKENDS:
            rows = [r for r in document['fixed_rows'] if (r['game'], r['backend']) == (game['id'], backend)]
            k_max = max(game['PM_k_max'] if backend.startswith('PM') else game['AD_k_max'])
            t_max = game['t_max'] if full_caps else game['fixed_t_max']
            grids.append('<figure style="margin:0"><figcaption>' +
                         escape(game['label']) + '</figcaption>' +
                         grid_svg(backend, rows, k_max, t_max) + '</figure>')
            candidates, confirmed, _ = pareto(rows)
            summary.append([game['label'], backend, confirmed, candidates,
                            [(r['k'], r['t']) for r in rows if r['outcome'] in ('timeout', 'memory', 'output limit')]])
    return ('<div style="display:flex;flex-wrap:wrap;gap:12px">' + ''.join(grids) + '</div>' + legend_svg()), summary


def shape_html(shape):
    """Render a recorded answer's occupied branching and H/T/S counts."""
    if shape is None:
        return '<p>No small reference certificate was recorded.</p>'
    html = ['<div style="display:flex;gap:30px">']
    close_children = object()
    for name, tree in zip(('Even', 'Odd'), shape):
        html.append(f'<div><b>{name}</b><ul>')
        stack = [tree]
        while stack:
            node = stack.pop()
            if node is close_children:
                html.append('</ul></li>')
            elif node is None:
                html.append('<li>empty</li>')
            else:
                label = escape(f"bound {node['h']}: H={node['H']}, T={node['T']}, S={node['S']}")
                html.append('<li>' + label)
                if node['children']:
                    html.append('<ul>')
                    stack.append(close_children)
                    stack.extend(reversed(node['children']))
                else:
                    html.append('</li>')
        html.append('</ul></div>')
    return ''.join(html) + '</div>'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('worker', 'run', 'check'))
    parser.add_argument('--family', choices=('cabp', 'ladder', 'recursiveladder', 'nester', 'nester-mu'))
    parser.add_argument('--build-dir', type=Path, default=DEFAULT_BUILD)
    parser.add_argument('--plan-only', action='store_true', help='Print explicit fixed-pair decisions and exit')
    parser.add_argument('--lace-deque', type=int, default=DEFAULT_DEQUE, help='Tasks in the single Lace worker deque')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--seconds', type=float, help='Deadline per case (default 600 for CABP, 60 elsewhere)')
    parser.add_argument('--memory-gib', type=int, default=2)
    parser.add_argument('--jobs', type=int, default=2, help='Concurrent cases (default 2, forced to 1 for Zielonka baselines)')
    parser.add_argument('--orders', choices=SUPPORTED_ORDERS, nargs='+', default=list(ORDERS))
    parser.add_argument('--games', nargs='+', metavar='ID', help='Manifest game IDs')
    parser.add_argument('--backends', choices=(*BACKENDS, *BASELINES), nargs='+')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--pairs-only', action='store_true', help='Measure only the given fixed pairs')
    mode.add_argument('--min-t', action='store_true', help='Find the least solving fixed t at each admissible k')
    parser.add_argument('--pairs', type=parse_pair, nargs='+', metavar='K:T')
    parser.add_argument('--oink', type=Path, default=DEFAULT_OINK, help='Oink executable for zielonka@oink')
    parser.add_argument('--no-fixed', action='store_true')
    args = parser.parse_args()
    if args.command == 'worker':
        worker(json.load(sys.stdin))
    else:
        if args.family is None:
            parser.error('--family is required')
        if args.command == 'run':
            if args.pairs_only != bool(args.pairs) or (args.pairs_only and args.no_fixed):
                parser.error('Use --pairs-only with --pairs K:T ... and omit --no-fixed')
            run(args.family, args.build_dir, args.seconds, args.memory_gib, args.jobs, args.output,
                orders=args.orders, fixed=not args.no_fixed, games=args.games, backends=args.backends,
                pairs=args.pairs, oink=args.oink, lace_deque=args.lace_deque, plan_only=args.plan_only,
                min_t=args.min_t)
        else:
            recorded(args.family, args.output)


if __name__ == '__main__':
    main()
