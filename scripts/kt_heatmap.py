#!/usr/bin/env python3
"""Collect host parameters on Keiren v1 and SYNTCOMP v2026.

Plain lifting uses the universal host: t=floor(log2 N), K_p=min(H_p,t+1).
PM and the iterative searches record the pair at completion."""
import argparse
import bz2
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
from urllib.request import urlopen
import zipfile
import zlib

import gen_decomp as decomp
import gen_keiren as keiren
from kt_provenance import collector_digest, recording_provenance

ROOT = decomp.ROOT
# The release ZIP places the notebook helpers and data at its root.
NOTEBOOKS = ROOT / 'jupyter-examples' if (ROOT / 'jupyter-examples').is_dir() else ROOT
sys.path.insert(0, str(NOTEBOOKS))
from family_benchmarks import pin_binary, pin_file, sha256
import family_pair_plan
import gen_host_order
import kt_maps
from kt_maps import (BACKENDS, COUNTS, OINK, OPTIONAL, ORDERS, SKIP_CHAIN, ZIELONKA, apply_record, joint_pair,
                     lexicographic_order, retryable_outcome)

DATA = NOTEBOOKS / 'data/kt-heatmap'
CACHE = ROOT / '.cache/kt-heatmap'
MEMORY = 2 * 1024**3
SYNTCOMP_URL = 'https://github.com/SYNTCOMP/benchmarks/releases/download/v2026/parity.zip'
ZIP_SHA = '8e3f0c463cb816bd9a7696595d0d4629f1bad8526384b369896e9731e17fcd1a'
SUPPORTED_BACKENDS = (*BACKENDS, *OPTIONAL)
PLAYERS = ('even', 'odd')
DEVNULL = Path(os.devnull)
RESERVE = 64 << 20
ZIP_BYTES = 129237265
DEFAULT_BUILD = ROOT / '.cache/cabp/native-new-kt-stats'


def commands(backends=BACKENDS, *, explicit_plain=()):
    """Expand journal commands. Older pinned binaries used implicit plain passes."""
    specs = {b.name: b for b in decomp.BACKENDS}
    result = {}
    for name in dict.fromkeys((*backends, 'zielonka')):
        order = ORDERS.get(name)
        base = name.replace('-floors', '')
        if order:
            base = base.replace('-' + order, '')
        b = specs['pm-strahler+iter' if name == 'pm-strahler-adaptive+iter' else base]
        flags = [opt for opt in b.options if opt not in ('--no-iter-shave', '--no-prefix-floors')]
        if b.binary in explicit_plain and name in ('lifting', *kt_maps.PLAIN_PM):
            flags.append('--no-iter-shave')
        if order:
            flags.append('--search=' + order)
        elif name == 'pm-strahler-adaptive+iter':
            flags.append('--search=lexicographic')
        if '-floors' in name:
            flags.append('--prefix-floors')
        if name.startswith('lifting'):
            flags.append(f'--max-host-leaves={keiren.MAX_HOST_LEAVES}')
        result[name] = [b.binary, *flags, '--format=stats']
    return result


def keiren_index(path):
    index = {}
    with path.open(newline='') as stream:
        for row in csv.DictReader(stream):
            info = index.setdefault(row['game'], {})
            for field in keiren.GAME_FIELDS:
                if row[field] and info.setdefault(field, int(row[field])) != int(row[field]):
                    raise ValueError(f'Conflicting {field} for {row["game"]}')
            value = row['reference_solution']
            if value in ('true', 'false'):
                winner = 'even' if value == 'true' else 'odd'
                if info.setdefault('published_start', winner) != winner:
                    raise ValueError(f'Conflicting references for {row["game"]}')
    return index


class ScratchLimit(ValueError):
    pass


def chunks(source, check):
    while True:
        check()
        chunk = source.read(1 << 20)
        if not chunk:
            return
        yield chunk


def checked_digest(path, check):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in chunks(stream, check):
            digest.update(chunk)
    return digest.hexdigest()


def copy_limited(source, target, limit, check):
    written = 0
    for chunk in chunks(source, check):
        written += len(chunk)
        if written > limit:
            raise ScratchLimit('scratch file exceeds available budget')
        target.write(chunk)


def allowance(directory, budget):
    used = sum(p.stat().st_size for p in directory.rglob('*') if p.is_file())
    return max(0, min(budget - used, shutil.disk_usage(directory).free - RESERVE))


def syntcomp_zip(cache, check):
    path = cache / 'v2026-parity.zip'
    if not path.exists():
        with path.with_suffix('.lock').open('a') as lock:
            while True:
                check()
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    time.sleep(0.1)
            if not path.exists():
                part = path.with_suffix('.part')
                def fetch():
                    with part.open('wb') as target, urlopen(SYNTCOMP_URL, timeout=60) as source:
                        copy_limited(source, target, min(ZIP_BYTES, shutil.disk_usage(cache).free - RESERVE), check)
                    if checked_digest(part, check) != ZIP_SHA:
                        raise ValueError('Incorrect v2026 asset digest')
                    part.replace(path)
                try:
                    keiren.retry(fetch, check)
                finally:
                    part.unlink(missing_ok=True)
    if checked_digest(path, check) != ZIP_SHA:
        raise ValueError(f'Incorrect v2026 asset digest in {path}')
    return zipfile.ZipFile(path)


def keiren_members(archive_error, check):
    for part, file_id in keiren.ARCHIVES.items():
        check()
        try:
            with keiren.remote_zip(file_id, check) as archive:
                entries = keiren.game_members(archive)
                if not entries:
                    raise ValueError(f'Empty Figshare part {part}')
                for m in entries:
                    yield archive, m, m.filename.removesuffix('.bz2'), part
        except InterruptedError:
            raise
        except (*keiren.NETWORK_ERRORS, ValueError, zlib.error, NotImplementedError) as error:
            archive_error(part, error)


def select_games(paths, pattern, limit):
    matches = {path for path in paths if pattern.search(path)}
    if limit is None:
        return matches
    return set(sorted(matches, key=lambda p: (hashlib.sha256(p.encode()).digest(), p))[:limit])


def print_summary(dataset, catalog, attempted, runs):
    complete, message = kt_maps.campaign_status(dataset, catalog, attempted, runs)
    print(message)
    table = csv.writer(sys.stdout, delimiter='\t', lineterminator='\n')
    counts = {name: kt_maps.outcomes(rows, len(catalog)) for name, rows in runs.items()}
    table.writerow(['Backend', *next(iter(counts.values()))])
    for name, row in counts.items():
        table.writerow([kt_maps.LABELS[name], *row.values()])
    return complete


def lexicographic_rounds(rounds):
    """AD lexicographic shaving prints only t. A productive pass repeats its pair; any other
    pass advances t, or moves to t=0 at the next K."""
    pairs, k, previous = [], 1, None
    for t, n in rounds:
        if previous is None:
            same = t == 0
        elif previous[1]:
            same = t == previous[0]
        else:
            same = t == previous[0] + 1
            if not same and t == 0:
                k, same = k + 1, True
        if not same:
            raise ValueError('Shaving rounds leave the lexicographic order')
        pairs.append(([k, t], n))
        previous = t, n
    return pairs


def stats_summary(name, path, outcome, vertices, command=()):
    """Read completed rounds from stderr, using the backend command for any host cap overrides."""
    finished = outcome in ('complete', 'partial')
    pm = name.startswith('pm-')
    iterative = name.endswith('+iter')
    k_field = 'k' if pm else 'K'
    fields = ('k', 't', 'depth') if pm else ('H', 'K', 't')
    parameters, won, rounds = {}, [0, 0], []
    scc = SKIP_CHAIN.get(name) == 'skip-chain-scc'
    extra = {'scc_probe': None} if scc else {}
    rank = bounds = None
    accounted = 0
    start = endpoint = passes = None
    with path.open(errors='replace') as stream:
        for line in stream:
            if not line.endswith('\n'):
                continue
            label, _, body = line.partition(': ')
            if label == 'scc-rank':
                match = re.fullmatch(r'r=(\d+) probe=(?:none|\((\d+),(\d+)\))\n', body)
                if not scc or rank is not None or not match or not 1 <= int(match[1]) <= 7:
                    raise ValueError('Invalid SCC rank report')
                rank = int(match[1])
                if match[2] is not None:
                    extra['scc_probe'] = [int(match[2]), int(match[3])]
                continue
            if scc and label == 'lifting' and 'height=' in body:
                values = dict(re.findall(r'(\w+)=(\w+)', body))
                bounds = [int(values['height']), int(values['t_full'])]
                continue
            if label == 'Lexicographic search':
                if match := re.fullmatch(r'complete at \(K,t\)=\((\d+),(\d+)\)\n', body):
                    endpoint = [int(match[1]), int(match[2])]
                continue
            if label == 'strahler' and name == 'pm-strahler-lexicographic':
                passes = int(re.search(r'round=(\d+)', body)[1])
                continue
            side = label.rsplit(' ', 1)[-1]
            if side not in PLAYERS and label not in ('iter-shave', 'start'):
                continue
            values = dict(re.findall(r'(\w+)=(\S+)', body))
            if label == 'start':
                start = values['winner']
            elif label == 'iter-shave' and 'round' in values:  # AD
                t = int(values['t'])
                pair = [int(values['k']), t] if name in SKIP_CHAIN else t
                rounds.append((pair, int(values['shaved'])))
                for i, p in enumerate(PLAYERS):
                    won[i] += int(values[p])
            elif side in PLAYERS:
                i = PLAYERS.index(side)
                if name not in ZIELONKA:
                    parameters[side] = {key: int(values[key]) for key in fields}
                if pm:
                    if '-floors' in name:
                        extra['floor_stats_scope'] = kt_maps.FLOOR_STATS_SCOPE[name]
                        extra['floored_vertices'] = extra.get('floored_vertices', 0) + int(values['floored_vertices'])
                        extra['floor_seconds'] = extra.get('floor_seconds', 0.0) + float(values['floor_seconds'])
                    won[i] += int(values['non_top']) + int(values['attracted'])
                    if iterative and side == 'odd':
                        total = sum(won)
                        rounds.append((joint_pair(parameters, k_field), total - accounted))
                        accounted = total
                elif not iterative:
                    won[i] = int(values.get('region', values.get('dominion')))
    if outcome == 'complete' and (start not in PLAYERS or
                                  (vertices is not None and sum(won) != vertices)):
        raise ValueError('Missing start winner or incomplete winner counts')
    if name in ZIELONKA:
        return dict(start_winner=start, won=won)
    if name == 'lifting-adaptive+iter' and len(parameters) == 2:
        height = max(p['H'] for p in parameters.values())
        # --adaptive-t selects K_p=min(H_p,t+1) and prints only t for earlier rounds.
        rounds = [([min(height, t + 1), t], n) for t, n in rounds]
    elif name == 'lifting-sym-lexicographic+iter':
        rounds = lexicographic_rounds(rounds)
    if scc:
        k_cap, leaf_limit = kt_maps.ad_host_caps(command)
        probe = extra['scc_probe']
        # We check consistency without recomputing rank, so probe=none fits the same history
        # when the probe is the first table pair after the chain (such as (2,1) with --tree-k=2).
        if probe is not None:
            t_max = vertices.bit_length() - 1 if vertices is not None else None
            height, reported_t = bounds or (None, t_max)
            if bounds and t_max is not None and bounds[1] != t_max:
                raise ValueError('SCC schedule bounds differ from vertex count')
            if not kt_maps.valid_scc_probe(probe, (rank,), height, reported_t, k_cap, leaf_limit):
                raise ValueError('SCC probe differs from the capped rank')
        seen = set()
        for (pair, shaved), (following, _) in zip(rounds, rounds[1:]):
            seen.add(tuple(pair))
            if (pair == following) != bool(shaved) or (not shaved and tuple(following) in seen):
                raise ValueError('SCC shaving rounds repeat or advance out of order')
        if rank is None and any(pair != [1, 0] for pair, _ in rounds):
            raise ValueError('Missing SCC rank report after chain stall')
        if bounds and outcome != 'complete':
            extra['schedule_bounds'] = bounds
    if not finished:
        # A killed PM can have printed earlier rounds. AD prints its history at the end.
        if rounds and (pm or scc or len(parameters) == 2):
            return dict(pairs_used=list(dict.fromkeys(tuple(pair) for pair, _ in rounds)),
                        **extra)
        return extra
    terminal = joint_pair(parameters, k_field)
    if name.startswith('lifting-sym-lexicographic') and outcome == 'complete' and endpoint != terminal:
        raise ValueError('Search line and terminal parameters disagree')
    if iterative:
        last_pair = rounds[-1][0] if rounds else None
        if scc and leaf_limit == 0 and outcome == 'partial' and not rounds:
            last_pair = [0, 0]  # The solver reports zero parameters when even the chain is too large.
        if last_pair != terminal:
            raise ValueError('Round history and terminal parameters disagree')
        productive = [pair for pair, n in rounds if n]
        final = productive[-1] if productive else None
        used = list(dict.fromkeys(tuple(pair) for pair, _ in rounds))
    else:
        final, used = terminal, None
        if name == 'pm-strahler-lexicographic' and outcome == 'complete':
            # One pass per pair. The round counter places the endpoint in the order.
            used = lexicographic_order(*terminal, sum(won).bit_length() - 1)
            if passes != len(used):
                raise ValueError('Round counter and lexicographic endpoint disagree')
    if outcome == 'complete' and final is None:
        raise ValueError('Complete run has no productive pair')
    return dict(final_pair=final if outcome == 'complete' else None, parameters=parameters,
                pairs_used=used, start_winner=start, won=won, **extra)


def knor_info(pg):
    """Knor's write_pgsolver emits a count, then one complete line per ID in order."""
    priorities = set()
    count = edges = 0
    with pg.open() as stream:
        header = re.fullmatch(r'parity (\d+);\n', stream.readline())
        if not header or not (declared := int(header[1])):
            raise ValueError('missing or empty Knor vertex count')
        for line in stream:
            record = decomp.VERTEX.fullmatch(line.rstrip('\n'))
            if not record or int(record[1]) != count or count >= declared:
                raise ValueError(f'invalid Knor vertex record at ID {count}')
            successors = record[3].split(',')
            if any(int(v) >= declared for v in successors):
                raise ValueError(f'out-of-range Knor successor at ID {count}')
            edges += len(successors)
            priorities.add(int(record[2]))
            count += 1
    if count != declared:
        raise ValueError(f'Knor declared {declared} vertices and emitted {count}')
    ordered = sorted(priorities)
    compact_max = ordered[0] % 2 + sum(1 if (a - b) % 2 else 2 for a, b in zip(ordered, ordered[1:]))
    return count, edges, len(ordered), ordered[-1], compact_max


def run_native(command, game, stdout, stderr, seconds, check, file_limit, *, solver=True):
    if file_limit <= 0:
        return dict(outcome='scratch limit', detail='no scratch space available', seconds=None)
    started = time.monotonic()
    proc = keiren.execute(command, game, stdout, stderr, started + seconds, MEMORY,
                          check_cancelled=check, file_limit=file_limit)
    elapsed = time.monotonic() - started
    outcome, detail = keiren.classify(proc, keiren.read_stderr(stderr), MEMORY, solver=solver)
    if any(p != DEVNULL and p.stat().st_size >= file_limit for p in (stdout, stderr)):
        outcome, detail = 'scratch limit', 'scratch file reached its size limit'
    return dict(outcome=outcome, seconds=round(elapsed, 6), peak_rss_mib=round(proc.peak_rss_mib, 3),
                detail=detail[:500], returncode=proc.code)


def solve(name, command, game, directory, seconds, vertices, check, file_limit, *, stdout=DEVNULL):
    err = directory / (name + '.err')
    try:
        row = run_native(command, game, stdout, err, seconds, check, file_limit)
        if row['outcome'] in ('complete', 'partial') or (name.endswith(('+iter', '-floors')) and err.exists()):
            try:
                row.update(stats_summary(name, err, row['outcome'], vertices, command))
            except (KeyError, ValueError) as error:
                if row['outcome'] in ('complete', 'partial') or SKIP_CHAIN.get(name) == 'skip-chain-scc':
                    row.update(outcome='stats error', detail=str(error))
        return row
    except InterruptedError:
        raise
    except OSError as error:
        return dict(outcome='member I/O error', detail=str(error)[:500], seconds=None)
    finally:
        err.unlink(missing_ok=True)


def append(stream, record):
    stream.write(json.dumps(record, separators=(',', ':'), allow_nan=False).encode() + b'\n')
    stream.flush()
    os.fsync(stream.fileno())


def record(stream, checkpoints, runs, row, command=()):
    apply_record(checkpoints, runs, row, command)
    append(stream, row)


def resume(stream, config):
    """A newline commits a key. Only an interrupted trailing append can be discarded."""
    stream.seek(0)
    checkpoints, runs = {}, {name: {} for name in SUPPORTED_BACKENDS if name in config.get('commands', BACKENDS)}
    header_seen = False
    while line := stream.readline():
        if not line.endswith(b'\n'):
            if not header_seen:
                raise ValueError('Incomplete recording header. Choose a separate --output.')
            stream.truncate(stream.tell() - len(line))
            break
        row = json.loads(line)
        if header_seen:
            apply_record(checkpoints, runs, row, config.get('commands', {}).get(row.get('backend'), ()))
        elif recording_provenance(row) != recording_provenance(config):
            raise ValueError('Recording provenance or limits differ. Choose a separate --output.')
        header_seen = True
    if not header_seen:
        append(stream, config)
    return checkpoints, runs


def skip_reason(info, backend=None):
    # Both adjacency arrays and the vertex/offset tables must coexist in PGGame.
    word = struct.calcsize('P')
    n, m = info.get('vertices') or 0, info.get('edges') or 0
    if 2 * word * (m + n + 1) + struct.calcsize('@QQiP') * n >= MEMORY:
        return 'input memory limit'
    if backend:
        # Without --compress, each distinct priority keeps its parity and a separate level.
        lower = (info.get('distinct_priorities') or 1) - 1
        if info.get('maximum_priority') is not None:
            lower += (info['maximum_priority'] - lower) % 2
        maximum = info.get('compact_maximum')
        maximum = lower if maximum is None else maximum
        int_max = (1 << (8 * struct.calcsize('i') - 1)) - 1
        if backend.startswith('pm-') and maximum >= int_max:
            return 'PM priority index limit'
        if backend.startswith('lifting') and (maximum + 1) // 2 + 1 >= int_max:
            return 'Strahler host dimension limit'
        if backend in ZIELONKA and maximum >= (1 << 64) - 1:
            return 'Zielonka witness bound limit'
    return None


def previously_skipped(path, dataset, backends):
    snapshot = path.read_bytes()
    header, runs = kt_maps.read_recording(path, dataset, strict=True, backends=backends, snapshot=snapshot)
    if header is None:
        raise ValueError(f'No recording in {path}')
    selected = {}
    for backend in backends or header.get('commands', runs):
        for game, row in runs.get(backend, {}).items():
            if row['outcome'] == 'priority depth limit' and not skip_reason(row, backend):
                selected.setdefault(game, {})[backend] = row['pg_sha256']
    return selected, hashlib.sha256(snapshot).hexdigest()


def supplement_complete(targets, runs, selected=()):
    expected = {(game, backend) for game, backends in targets.items()
                for backend in backends if not selected or backend in selected}
    recorded = {(game, backend) for backend, rows in runs.items() for game in rows}
    if recorded - expected:
        raise ValueError('Supplement contains outcomes outside the selected priority skips')
    if not expected:
        print('No priority skip targets match the selected backends.')
        return False
    print(f'{len(recorded)} of {len(expected)} selected game/backend outcomes recorded.')
    return recorded == expected


def extract(archive, member, path, limit, knor, check):
    def copy():
        opener = archive.open if knor else lambda m: keiren.open_member(archive, m)
        with opener(member) as raw, path.open('wb') as target:
            if knor:
                copy_limited(raw, target, limit, check)
            else:
                with bz2.open(raw) as source:
                    copy_limited(source, target, limit, check)
    keiren.retry(copy, check)


def check_hash(state, field, path, check):
    digest = checked_digest(path, check)
    if state.get(field) and state[field] != digest:
        raise ValueError(f'{field} mismatch: expected {state[field]}, got {digest}')
    state[field] = digest


def inspect_pg(state, temp, knor, args, check, file_limit):
    directory = temp.parent
    out = directory / 'info.json'
    command = ([sys.executable, __file__, '_knor_info', temp] if knor else
               [sys.executable, keiren.SCRIPT, '_game_info', temp])
    result = run_native(command, DEVNULL, out, directory / 'info.err', args.seconds, check,
                        file_limit, solver=False)
    if result['outcome'] != 'complete':
        state['detail'] = result['detail']
        if knor:
            state['conversion']['validation'] = result
            outcome = 'invalid output' if result['outcome'] == 'error' else 'validation ' + result['outcome']
            state['conversion']['outcome'] = outcome
            return 'conversion ' + outcome
        state['metadata_error'] = result
        # Keiren supplies the PG directly. Unknown dimensions do not preclude a verified solve.
        return None
    fields = (*keiren.GAME_FIELDS, 'compact_maximum') if knor else keiren.GAME_FIELDS
    state.update(zip(fields, json.loads(out.read_bytes()), strict=True))
    return None


def prepare(state, archive, member, directory, knor, args, check):
    pg = directory / 'input.pg'

    def space():
        return allowance(directory.parent, args.scratch_bytes)

    if skip_reason(state):
        return 'input memory limit'
    if pg.exists() and state.get('pg_sha256'):
        check_hash(state, 'pg_sha256', pg, check)
        return 'ready'

    temp = directory / 'input.part'
    if knor:
        hoa = directory / 'input.ehoa'
        extract(archive, member, hoa, space(), knor, check)
        check_hash(state, 'ehoa_sha256', hoa, check)
        with hoa.open('rb') as stream:
            for line in stream:
                check()
                if line.startswith(b'acc-name:'):
                    names = line.partition(b':')[2].split()
                    if not names:
                        raise ValueError('empty HOA acceptance name')
                    acceptance = names[0].decode()
                    if acceptance != 'parity':
                        state['conversion'] = dict(outcome='unsupported acceptance', detail=acceptance, seconds=None)
                        return 'unsupported acceptance'
                    break
                if line.strip() == b'--BODY--':
                    break
        conversion = run_native([knor, '--print-game', hoa], DEVNULL, temp, directory / 'knor.err',
                                args.seconds, check, space() // 2, solver=False)
        state['conversion'] = conversion
        hoa.unlink()
        if conversion['outcome'] != 'complete':
            return 'conversion ' + conversion['outcome']
    else:
        extract(archive, member, temp, space(), knor, check)

    if knor or any(state.get(f) is None for f in keiren.GAME_FIELDS):
        failure = inspect_pg(state, temp, knor, args, check, space() // 2)
        if failure:
            return failure
    check_hash(state, 'pg_sha256', temp, check)
    temp.replace(pg)
    return skip_reason(state) or 'ready'


def reference(state, commands_by_name, directory, args, check):
    game = state['game']
    if game in OINK and args.set == 'keiren':
        return dict(source='upstream Oink (KEIREN.md)', start_winner='even', won=OINK[game],
                    published_start=state.get('published_start'))
    if state.get('published_start'):
        return dict(source='reference_solution', start_winner=state['published_start'])
    reason = skip_reason(state, 'zielonka')
    ref = (dict(outcome=reason, seconds=None) if reason else
           solve('zielonka', commands_by_name['zielonka'], directory / 'input.pg', directory,
                 args.seconds, state['vertices'], check, allowance(directory.parent, args.scratch_bytes)))
    return dict(ref, source='zielonka')


def measure_game(args, archive, member, game, part, work, knor, index, commands_by_name,
                 checkpoints, runs, stream, check, skipped=None):
    backends = args.backends if skipped is None else skipped
    old = checkpoints.get(game)
    ready = old is not None and old['preparation'] == 'ready'
    retry_ready = args.retry_failed and ready
    retry_prep = args.retry_failed and old and not ready and retryable_outcome(old['preparation'])
    ref = (old or {}).get('reference') or {}
    retry_ref = retry_ready and retryable_outcome(ref.get('outcome', 'complete'), reference=True)
    requested = set(backends) | set((old or {}).get('replaces_backends', []))
    pending = [b for b in runs if b in requested and game not in runs[b]]
    if retry_ready:
        pending.extend(b for b in backends if game in runs[b] and retryable_outcome(runs[b][game]['outcome']))
    if not pending and not retry_prep and not retry_ref:
        return
    directory = work / ('game-' + hashlib.sha256(game.encode()).hexdigest())
    # One active input per recording. A hard kill can leave only this bounded workspace.
    for stale in work.glob('game-*'):
        if stale != directory:
            shutil.rmtree(stale)
    directory.mkdir(exist_ok=True)
    for artifact in directory.iterdir():
        if artifact.name != 'input.pg':
            artifact.unlink()
    state = (dict(old) if old else
             dict(type='game', game=game, archive=part, member=member.filename, pg_sha256=None,
                  **(dict.fromkeys(keiren.GAME_FIELDS) | index.get(game, {}))))
    if not old or retry_prep or ready:
        state.pop('detail', None)
        try:
            state['preparation'] = prepare(state, archive, member, directory, knor, args, check)
        except InterruptedError:
            raise
        except (*keiren.NETWORK_ERRORS, ValueError, zlib.error, NotImplementedError) as error:
            state.update(preparation='scratch limit' if isinstance(error, ScratchLimit) else 'member error',
                         detail=str(error)[:500])

    if skipped and state['preparation'] == 'ready' and any(
            digest and digest != state['pg_sha256'] for digest in skipped.values()):
        raise ValueError(f'{game}: input digest differs from the source journal')

    if ready and state['preparation'] != 'ready':
        detail = state.get('detail') or state.get('conversion', {}).get('detail', '')
        record(stream, checkpoints, runs, dict(type='restore_failure', game=game, attempt=old['attempt'],
                            pg_sha256=old['pg_sha256'], backends=pending, outcome=state['preparation'],
                            detail=detail))
        shutil.rmtree(directory)
        print(f'{game}: restore failed ({state["preparation"]})', flush=True)
        return

    if not old or retry_prep:
        state['replaces_backends'] = [b for b in runs if game in runs[b] or
                                      b in (old or {}).get('replaces_backends', [])]
        pending = [b for b in runs if b in requested or b in state['replaces_backends']]
        state['attempt'] = old['attempt'] + 1 if old else 1
        state['reference'] = None
        record(stream, checkpoints, runs, state)
    state = checkpoints[game]
    if state['preparation'] == 'ready' and (state.get('reference') is None or retry_ref):
        result = reference(state, commands_by_name, directory, args, check)
        row = dict(type='reference', game=game, attempt=state['attempt'], pg_sha256=state['pg_sha256'],
                   reference=result)
        if retry_ref:
            row['retry'] = True
        record(stream, checkpoints, runs, row)

    def save(name, result):
        row = dict(game=game, backend=name, attempt=state['attempt'], pg_sha256=state['pg_sha256'],
                   final_pair=None, parameters=None, pairs_used=None, start_winner=None, won=None) | result
        if game in runs[name]:
            row['retry'] = True
        record(stream, checkpoints, runs, row, commands_by_name.get(name, ()))

    active = []
    for name in pending:
        reason = skip_reason(state, name)
        if not reason and state['preparation'] != 'ready':
            reason = state['preparation']
        if reason:
            save(name, dict(outcome=reason, seconds=None))
        else:
            active.append(name)
    if active:
        slots = min(args.jobs, len(active))
        file_limit = allowance(work, args.scratch_bytes) // slots
        with ThreadPoolExecutor(max_workers=slots) as pool:
            futures = {pool.submit(solve, name, commands_by_name[name], directory / 'input.pg', directory,
                                   args.seconds, state['vertices'], check, file_limit): name for name in active}
            for future in as_completed(futures):
                save(futures[future], future.result())
    shutil.rmtree(directory)
    print(f'{game}: saved {len(pending)} backend(s)', flush=True)


def preflight(commands_by_name, directory, args, check):
    game = ROOT / 'tests/games/even_loop.pg'
    stdout = directory / 'preflight.out'
    limit = allowance(directory.parent, args.scratch_bytes) // 2
    try:
        for name, command in commands_by_name.items():
            result = solve(name, command, game, directory, args.seconds, 1, check, limit, stdout=stdout)
            if (result['outcome'] != 'complete' or result['start_winner'] != 'even'
                    or result['won'] != [1, 0] or stdout.stat().st_size):
                detail = result.get('detail') or 'expected an Even win, counts [1, 0] and empty stdout'
                raise ValueError(f'{name} --format=stats preflight failed on {game.name}: {detail}')
    finally:
        stdout.unlink(missing_ok=True)


def collect(args, stream, work, check):
    skipped = None
    if args.only_skipped_in:
        skipped, source_digest = previously_skipped(args.only_skipped_in, args.set, args.backends)
        selected = select_games(skipped, args.games, args.max_games)
        if not selected:
            raise ValueError('No matching priority depth skips in the source journal')
    binaries, stamps = {}, {}
    pins = work / 'tools'
    if pins.exists():
        shutil.rmtree(pins)
    files = [args.build_dir / name for name in ('pg2adot', 'pg2pmdot')]
    if args.set == 'syntcomp':
        files.append(args.knor)
    if sum(p.stat().st_size for p in files) > allowance(work, args.scratch_bytes):
        raise ScratchLimit('insufficient scratch space to stage the pinned binaries')
    explicit_plain = set()
    for binary in ('pg2adot', 'pg2pmdot'):
        binaries[binary], stamps[binary] = pin_binary(args.build_dir / binary, pins, binary)
        help_result = subprocess.run([binaries[binary], '--help'], capture_output=True, timeout=args.seconds)
        if help_result.returncode == 0 and b'--no-iter-shave' in help_result.stdout:
            explicit_plain.add(binary)
    active = (set(BACKENDS) | set(args.backends) if skipped is None else
              {b for game in selected for b in skipped[game]})
    flags = commands(SUPPORTED_BACKENDS, explicit_plain=explicit_plain)
    stream.seek(0)
    first = stream.readline()
    header = json.loads(first) if first.endswith(b'\n') else {}
    if 'zielonka-sym' not in active and 'zielonka-sym' not in header.get('commands', {}):
        del flags['zielonka-sym']
    commands_by_name = {name: [binaries[binary], *opts] for name, (binary, *opts) in flags.items()}
    preflight({b: cmd for b, cmd in commands_by_name.items() if b == 'zielonka' or b in active},
              pins, args, check)
    config = dict(schema=2, set=args.set, seconds=args.seconds, jobs=args.jobs, memory_bytes=MEMORY,
                  scratch_bytes=args.scratch_bytes, reserve_bytes=RESERVE,
                  expected_games=COUNTS[args.set], commands=flags, binaries=stamps,
                  pm_backend='simd', machine=keiren.machine_info(), metadata_seconds=args.seconds,
                  collector_sha256={path.name: collector_digest(path, commands=flags) for path in
                                    map(Path, (__file__, keiren.__file__, decomp.__file__, kt_maps.__file__,
                                               family_pair_plan.__file__, gen_host_order.__file__))})
    if args.set == 'syntcomp':
        manifest = json.loads((NOTEBOOKS / 'cabp/manifest.json').read_bytes())
        digest = args.knor_sha256 or manifest['reference_knor_sha256']
        knor = pin_file(args.knor, pins / 'knor', digest, 0o555)
        config.update(release='v2026', asset_url=SYNTCOMP_URL, asset_sha256=ZIP_SHA,
                      converter=['knor', '--print-game'], knor_sha256=digest,
                      knor_source=manifest['reference_knor_source'], conversion_seconds=args.seconds)
        if digest != manifest['reference_knor_sha256']:
            # Another build of the same source. Compare pg_sha256 with a reference journal.
            config['reference_knor_sha256'] = manifest['reference_knor_sha256']
        index = {}
    else:
        knor = None
        path = ROOT / 'keiren/results.csv'
        config.update(release='10.6084/m9.figshare.6004130.v1', archives=keiren.ARCHIVES,
                      reference_column='keiren/results.csv:reference_solution', reference_csv_sha256=sha256(path))
        index = keiren_index(path)
    if skipped is not None:
        config['priority_skip_targets'] = {g: list(skipped[g]) for g in sorted(selected)}
        config['only_skipped_in_sha256'] = source_digest
    elif not first:
        config['backends'] = list(args.backends)
    elif 'backends' in header:
        config['backends'] = header['backends']
    checkpoints, runs = resume(stream, config)
    failed_archives = []

    def archive_error(part, error):
        record(stream, checkpoints, runs, dict(type='archive_error', archive=part, detail=str(error)[:500]))
        failed_archives.append(part)

    with ExitStack() as stack:
        if skipped is None:
            stack.callback(lambda: print_summary(args.set, kt_maps.release_games(args.set), len(checkpoints),
                                                 kt_maps.reported_backends(runs, args.backends)))
        else:
            stack.callback(supplement_complete, config['priority_skip_targets'], runs)
        if args.set == 'syntcomp':
            release = stack.enter_context(syntcomp_zip(CACHE, check))
            entries = sorted((m for m in release.infolist() if m.filename.endswith('.ehoa')),
                             key=lambda m: m.filename)
            paths = [m.filename for m in entries]
            if len(set(paths)) != COUNTS[args.set] or len(paths) != COUNTS[args.set]:
                raise ValueError('Unexpected v2026 selection')
            members = ((release, m, m.filename, 'parity.zip') for m in entries)
        else:
            paths = index
            members = keiren_members(archive_error, check)
        if skipped is None:
            selected = select_games(paths, args.games, args.max_games)
        for archive, member, game, part in members:
            check()
            if game in selected:
                measure_game(args, archive, member, game, part, work, knor, index, commands_by_name,
                             checkpoints, runs, stream, check, None if skipped is None else skipped[game])
    if failed_archives:
        raise ValueError(f'Incomplete campaign: could not list {", ".join(failed_archives)}')
    full_catalog = skipped is None and not args.max_games and not args.games.pattern
    if not selected or (full_catalog and len(selected) != COUNTS[args.set]):
        raise ValueError(f'Unexpected selection size: {len(selected)}')
    if any(game not in runs[b] for game in selected
           for b in (args.backends if skipped is None else skipped[game])):
        raise ValueError('Incomplete campaign: missing outcomes for selected games')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--set', required=True, choices=COUNTS)
    parser.add_argument('--validate', action='store_true', help='check and summarize the journal offline')
    parser.add_argument('--backends', nargs='+', choices=SUPPORTED_BACKENDS,
                        help='default: the four standard backends for collection, all recorded backends for '
                             'backfill, or the journal selection for validation')
    parser.add_argument('--seconds', type=int, default=60)
    parser.add_argument('--jobs', type=int, choices=(1, 2), default=1)
    parser.add_argument('--output', type=Path, help=f'JSONL file (default {DATA.relative_to(ROOT)}/SET.jsonl)')
    parser.add_argument('--build-dir', type=Path, default=DEFAULT_BUILD)
    parser.add_argument('--knor', type=Path, default=ROOT / '.cache/cabp-generator/knor')
    parser.add_argument('--knor-sha256', help="accept another build of the manifest's knor source")
    parser.add_argument('--scratch-dir', type=Path, default=CACHE / 'scratch')
    parser.add_argument('--scratch-mib', type=int, default=4096, help='maximum scratch MiB per recording')
    parser.add_argument('--retry-failed', action='store_true',
                        help='retry failed preparations, references and selected backend measurements')
    parser.add_argument('--only-skipped-in', type=Path, metavar='OLD_JOURNAL',
                        help='collect only game/backend pairs with a historical priority depth limit into a new --output')
    parser.add_argument('--games', default='', help='regular expression on member paths')
    parser.add_argument('--max-games', type=int, help='take N matching paths ranked by SHA-256')
    args = parser.parse_args()
    if args.scratch_mib <= 0 or args.seconds <= 0 or (args.max_games is not None and args.max_games <= 0):
        parser.error('Budgets and sample sizes must be positive')
    args.scratch_bytes = args.scratch_mib << 20
    args.games = re.compile(args.games)
    explicit = tuple(dict.fromkeys(args.backends or ()))
    args.backends = explicit or (() if args.only_skipped_in else BACKENDS)
    output = args.output or DATA / f'{args.set}.jsonl'
    if args.validate:
        catalog = kt_maps.release_games(args.set)
        header, runs = kt_maps.read_recording(output, args.set, strict=True, catalog=catalog,
                                              backends=explicit, include_standard=False)
        if header is None:
            sys.exit(f'{output.name}: no data yet')
        if not explicit:
            if 'backends' in header:
                runs = {b: runs.get(b, {}) for b in header['backends']}
            else:
                # Legacy command tables pinned optional solvers even when they were never selected.
                standard = {b: {} for b in BACKENDS if b in header.get('commands', BACKENDS)}
                runs = standard | runs
        if 'priority_skip_targets' in header:
            complete = supplement_complete(header['priority_skip_targets'], runs, explicit)
        elif not runs:
            print('No backend outcomes recorded.')
            complete = False
        else:
            complete = print_summary(args.set, catalog, header['attempted_games'], runs)
        contradictions = sum(kt_maps.summary(rows)[3] for rows in runs.values())
        print(f'{contradictions} completions excluded by winner checks.')
        sys.exit(0 if complete and not contradictions else 1)
    if args.only_skipped_in and not args.output:
        parser.error('--only-skipped-in requires an explicit new --output')
    if args.only_skipped_in and not args.only_skipped_in.is_file():
        parser.error('the source journal must exist')
    key = hashlib.sha256(os.fsencode(output.resolve())).hexdigest()
    work = args.scratch_dir.resolve() / ('kt-' + key)
    if work.is_symlink():
        parser.error('the scratch work directory must not be a symlink')
    for journal in (output, args.only_skipped_in):
        if journal and any(p.resolve().is_relative_to(work) for p in (journal, *journal.parents)):
            parser.error('journals must be outside the scratch work directory')
    output.parent.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    cancelled = threading.Event()

    def check():
        if cancelled.is_set():
            raise InterruptedError('Collection interrupted')

    def stop(signum, frame):
        cancelled.set()

    with ExitStack() as handlers:
        for sig in (signal.SIGTERM, signal.SIGINT):
            handlers.callback(signal.signal, sig, signal.signal(sig, stop))
        os.environ['STRAHLER_PM_BACKEND'] = 'simd'
        for key in ('STRAHLER_AD_BACKEND', 'STRAHLER_BACKEND_REPORT'):
            os.environ.pop(key, None)
        with output.open('a+b') as stream:
            if args.only_skipped_in and os.path.samestat(os.fstat(stream.fileno()), args.only_skipped_in.stat()):
                parser.error('the source journal and --output must be different files')
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            work.mkdir(parents=True, exist_ok=True, mode=0o700)
            collect(args, stream, work, check)
            shutil.rmtree(work)

    check()


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '_knor_info':
        print(json.dumps(knor_info(Path(sys.argv[2]))))
    else:
        main()
