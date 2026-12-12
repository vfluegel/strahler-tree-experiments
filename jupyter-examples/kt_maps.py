"""Offline summaries of universal AD caps and search endpoints in kt_heatmap.py recordings."""
from collections import Counter
from hashlib import sha256
from html import escape
from io import BytesIO
from itertools import islice
from pathlib import Path
import csv
import json
import sys

# In the notebook ZIP gen_host_order.py sits alongside this module.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
try:
    from gen_host_order import host_size, lexicographic_order, ratio_order, table_schedule
finally:
    sys.path.pop(0)

ITERATIVE = ('lifting-adaptive+iter', 'pm-strahler-adaptive+iter')
BACKENDS = ('lifting', 'pm-strahler', *ITERATIVE)
PLAIN_PM = ('pm-strahler', 'pm-strahler-floors')
FLOOR_STATS_SCOPE = {'pm-strahler-floors': 'terminal_round',
                     'pm-strahler-skip-chain-tab-floors+iter': 'all_rounds'}
SKIP_CHAIN = {f'{backend}-{order}+iter': order for order in ('skip-chain', 'skip-chain-tab')
              for backend in ('lifting', 'pm-strahler')}
SKIP_CHAIN['lifting-sym-skip-chain-tab+iter'] = 'skip-chain-tab'
SKIP_CHAIN['pm-strahler-skip-chain-tab-floors+iter'] = 'skip-chain-tab'
SKIP_CHAIN['lifting-skip-chain-scc+iter'] = 'skip-chain-scc'
# Lexicographic order runs one pass per pair: k-major, t from 0 up to t_max.
LEXICOGRAPHIC = ('pm-strahler-lexicographic', 'lifting-sym-lexicographic', 'lifting-sym-lexicographic+iter')
EXTRA = ('lifting-adaptive', *LEXICOGRAPHIC)
ZIELONKA = ('zielonka', 'zielonka-sym')
OPTIONAL = (*SKIP_CHAIN, *EXTRA, 'pm-strahler-floors', *ZIELONKA)
ORDERS = SKIP_CHAIN | dict.fromkeys(LEXICOGRAPHIC, 'lexicographic')
LABELS = {'lifting': 'AD', 'pm-strahler': 'PM', 'lifting-adaptive+iter': 'AD adaptive + iter',
          'zielonka': 'Zielonka', 'zielonka-sym': 'Symmetric Zielonka',
          'pm-strahler-adaptive+iter': 'PM adaptive + iter',
          **{name: f'{"PM" if name.startswith("pm-") else "AD"} {order} + iter'
             for name, order in SKIP_CHAIN.items()},
          'lifting-adaptive': 'AD adaptive', 'pm-strahler-lexicographic': 'PM lexicographic',
          'lifting-sym-skip-chain-tab+iter': 'AD-sym skip-chain-tab + iter',
          'pm-strahler-floors': 'PM prefix floors',
          'pm-strahler-skip-chain-tab-floors+iter': 'PM skip-chain-tab prefix floors + iter',
          'lifting-sym-lexicographic': 'AD-sym lexicographic',
          'lifting-sym-lexicographic+iter': 'AD-sym lexicographic + iter'}
SETS = {'keiren': 'Keiren', 'syntcomp': 'SYNTCOMP 2026'}
CHECKPOINT_METADATA = {'type', 'archive', 'member', 'vertices', 'edges', 'distinct_priorities',
                       'maximum_priority', 'compact_maximum', 'ehoa_sha256', 'conversion', 'preparation',
                       'metadata_error', 'published_start', 'reference', 'replaces_backends'}


COUNTS = {'keiren': 1037, 'syntcomp': 484}


def release_games(dataset):
    here = Path(__file__).resolve().parent
    if dataset == 'keiren':
        # The release ZIP places shared assets alongside the notebooks.
        path = here / 'keiren/results.csv'
        if not path.exists():
            path = here.parent / 'keiren/results.csv'
        with path.open(newline='') as stream:
            games = {row['game'] for row in csv.DictReader(stream)}
    else:
        games = set((here / 'data/kt-heatmap/syntcomp-v2026-members.txt').read_text().splitlines())
    if len(games) != COUNTS[dataset]:
        raise ValueError(f'Unexpected {dataset} release catalog size: {len(games)}')
    return games


# KEIREN.md records upstream Oink's start winner and winning counts on these members.
OINK = {'mlsolver/games/FLCTLStarLimitClosuren=1.gm': [148284, 26383],
        'mlsolver/games/FLCTLStarLimitClosuren=1_compact.gm': [8276, 1309]}


def retryable_outcome(outcome, *, reference=False):
    if outcome == 'partial':
        return reference
    return outcome not in ('complete', 'unsupported acceptance', 'input memory limit', 'priority depth limit',
                           'PM priority index limit', 'Strahler host dimension limit', 'Zielonka witness bound limit')


def joint_pair(parameters, key):
    even, odd = (parameters[p] for p in ('even', 'odd'))
    if even['t'] != odd['t']:
        raise ValueError('Players have different t')
    return [max(even[key], odd[key]), even['t']]


def ad_host_caps(command):
    options = dict(arg.split('=', 1) for arg in map(str, command) if '=' in arg)
    k_cap = int(options.get('--tree-k', sys.maxsize))
    leaves = int(options.get('--max-host-leaves', 1_000_000))
    # SIZE_MAX disables the leaf check. Other limits reject saturated unsigned counts.
    return k_cap, None if leaves == 2 * sys.maxsize + 1 else min(leaves, 2**32 - 2)


def host_fits(pair, height, leaf_limit):
    # The taller AD host contains the shorter player's host with its clamped k.
    return leaf_limit is None or host_size(*pair, height, nodes=False) <= leaf_limit


def valid_scc_probe(probe, ranks, height, t_max, k_cap, leaf_limit):
    if (not isinstance(probe, (list, tuple)) or len(probe) != 2 or
            any(type(n) is not int or n < 1 for n in probe)):
        return False
    k, t = probe
    # A truncated report leaves some caps unknown. Try the smallest ones that admit the pair.
    height = k if height is None else height
    t_max = t if t_max is None else t_max
    return (any((k, t) == (min(r, height, k_cap, t_max + 1), min(r - 1, t_max)) for r in ranks)
            and host_fits(probe, height, leaf_limit))


def check_table_history(row, height, t_max, command=()):
    history = row.get('pairs_used')
    finished = row.get('outcome', 'complete') in ('complete', 'partial')
    error = f'Invalid round history for {row["game"]}, {row["backend"]}'
    k_cap, leaf_limit = (ad_host_caps(command) if row['backend'].startswith('lifting')
                         else (sys.maxsize, None))
    if history is None and not finished:
        history = []
    if leaf_limit == 0:
        if history != [] or row.get('scc_probe') is not None or row.get('outcome') == 'complete':
            raise ValueError(error)
        return
    if not isinstance(history, list) or (finished and not history):
        raise ValueError(error)
    if any(not isinstance(p, (list, tuple)) or len(p) != 2 or
           any(type(n) is not int for n in p) for p in history):
        raise ValueError(error)
    history = list(map(tuple, history))
    probe = row.get('scc_probe')
    if history and SKIP_CHAIN[row['backend']] == 'skip-chain-scc' and 'scc_probe' not in row:
        raise ValueError(f'{error}: missing SCC probe report')
    if probe is not None:
        if not valid_scc_probe(probe, range(2, 8), height, t_max, k_cap, leaf_limit):
            raise ValueError(f'{error}: invalid SCC probe for the host bounds')
        probe = tuple(probe)
        if (finished or len(history) > 1) and history[1:2] != [probe]:
            raise ValueError(f'{error}: expected SCC probe {probe} after the chain')
    if height is None or t_max is None:
        # A timeout can precede the solver's dimensions and round listing.
        if history not in ([], [(1, 0)]):
            raise ValueError(f'{error}: missing schedule bounds')
        return
    k_max = min(height, k_cap, t_max + 1)
    schedule = table_schedule('skip-chain-tab', height, k_max, t_max)
    if probe is not None:
        schedule = [schedule[0], probe, *(p for p in schedule[1:] if p != probe)]
    affordable = (pair for pair in schedule if host_fits(pair, height, leaf_limit))
    if history != list(islice(affordable, len(history))):
        raise ValueError(error)


def check_completion(row, vertices, compact_maximum=None, command=()):
    name = row['backend']
    pm = name.startswith('pm-')
    searched = name in SKIP_CHAIN or name in LEXICOGRAPHIC
    k_field, height_field = ('k', 'depth') if pm else ('K', 'H')
    parameters = row.get('parameters')
    won = row.get('won')
    winner = row.get('start_winner')
    if not (isinstance(won, list) and len(won) == 2 and all(type(n) is int and n >= 0 for n in won)
            and winner in ('even', 'odd') and won[int(winner == 'odd')] > 0
            and (vertices is None or sum(won) == vertices)):
        raise ValueError(f'Invalid winner counts for {row["game"]}, {name}')
    if name in ZIELONKA:
        return
    if not isinstance(parameters, dict) or set(parameters) != {'even', 'odd'}:
        raise ValueError(f'Missing player parameters for {row["game"]}, {name}')
    for side in parameters.values():
        if not (isinstance(side, dict) and all(type(side.get(f)) is int for f in (k_field, height_field, 't'))
                and side['t'] >= 0 and 1 <= side[k_field] <= side[height_field] + int(pm)
                and (pm or searched or side[k_field] == min(side['H'], side['t'] + 1))):
            raise ValueError(f'Invalid player parameters for {row["game"]}, {name}')
    even_height, odd_height = (parameters[side][height_field] for side in ('even', 'odd'))
    if (even_height - odd_height not in (0, -1 if pm else 1) or odd_height < 1):
        raise ValueError(f'Invalid player heights for {row["game"]}, {name}')
    if compact_maximum is not None:
        if type(compact_maximum) is not int or compact_maximum < 0:
            raise ValueError(f'Invalid compact maximum for {row["game"]}')
        expected_even = (compact_maximum + 1) // 2 + (0 if pm else 1)
        if (even_height, odd_height) != (expected_even, compact_maximum // 2 + 1):
            raise ValueError(f'Player heights differ from compact maximum for {row["game"]}, {name}')
    pair = joint_pair(parameters, k_field)
    k, t = pair
    t_max = sum(won).bit_length() - 1
    plain_pm = name in PLAIN_PM
    if (row['final_pair'] != pair or not all(type(n) is int for n in row['final_pair'])
            or (name == 'lifting' and t != t_max)
            or not int(plain_pm) <= t <= max(t_max, int(plain_pm))
            or ((pm or searched) and (k > t_max + 1 + int(plain_pm) or any(
                side[k_field] != min(k, side[height_field] + int(pm)) for side in parameters.values())))):
        raise ValueError(f'Invalid final pair for {row["game"]}, {name}')
    history = row.get('pairs_used')
    if name in (*ITERATIVE, *SKIP_CHAIN, 'pm-strahler-lexicographic', 'lifting-sym-lexicographic+iter'):
        if not isinstance(history, list) or not history:
            raise ValueError(f'Invalid round history for {row["game"]}, {name}')
        if SKIP_CHAIN.get(name) in ('skip-chain-tab', 'skip-chain-scc'):
            check_table_history(row, max(even_height, odd_height) + int(pm), t_max, command)
            if tuple(history[-1]) != (k, t):
                raise ValueError(f'Invalid round history endpoint for {row["game"]}, {name}')
            return
        elif pm or searched:
            order = [pair for pair in lexicographic_order(k, t, t_max)
                     if name not in SKIP_CHAIN or pair == (1, 0) or pair >= (2, 1)]
        else:
            height = max(even_height, odd_height)
            order = [(min(height, b + 1), b) for b in range(t + 1)]
        if len(history) != len(order) or order[-1] != (k, t):
            raise ValueError(f'Invalid round history length for {row["game"]}, {name}')
        for visited, expected in zip(history, order):
            if (not isinstance(visited, (list, tuple)) or tuple(visited) != expected
                    or any(type(n) is not int for n in visited)):
                raise ValueError(f'Invalid round history at {expected} for {row["game"]}, {name}')
    elif history is not None:
        raise ValueError(f'Unexpected round history for {row["game"]}, {name}')


def check_measurement(row, vertices, maximum, command=()):
    if row['backend'] in ZIELONKA and (row.get('parameters') is not None or row.get('pairs_used') is not None):
        raise ValueError(f'Unexpected host parameters for {row["game"]}, {row["backend"]}')
    if row['outcome'] == 'complete':
        check_completion(row, vertices, maximum, command)
    elif SKIP_CHAIN.get(row['backend']) == 'skip-chain-scc':
        height = (maximum + 1) // 2 + 1 if maximum is not None else None
        if height is None and row.get('parameters'):
            height = row['parameters']['even']['H']
        t_max = vertices.bit_length() - 1 if vertices is not None else None
        if 'schedule_bounds' in row:
            bounds = row['schedule_bounds']
            if (not isinstance(bounds, list) or len(bounds) != 2 or
                    any(type(n) is not int for n in bounds) or
                    bounds[0] < 1 or not 0 <= bounds[1] < 64 or
                    (height is not None and height != bounds[0]) or
                    (t_max is not None and t_max != bounds[1])):
                raise ValueError(f'Invalid schedule bounds for {row["game"]}')
            height, t_max = bounds
        check_table_history(row, height, t_max, command)
    history = row.get('pairs_used')
    if (row['outcome'] in ('partial', 'timeout') and row.get('parameters') is not None
            and (history is not None or row['backend'].endswith('+iter'))):
        terminal = joint_pair(row['parameters'], 'k' if row['backend'].startswith('pm-') else 'K')
        if not history and terminal == [0, 0] and ad_host_caps(command)[1] == 0:
            return  # The leaf cap excluded even the chain.
        if not history or history[-1] not in (terminal, tuple(terminal)):
            raise ValueError(f'Invalid round history endpoint for {row["game"]}, {row["backend"]}')


def apply_record(checkpoints, runs, row, command=()):
    if 'backend' in row and 'type' in row:
        raise ValueError(f'Backend row carries checkpoint field type: {row["type"]}')
    if row.get('type') == 'archive_error':
        return
    game = row['game']
    previous = checkpoints.get(game)
    if row.get('type') == 'game':
        if extra := row.keys() - CHECKPOINT_METADATA - {'game', 'attempt', 'pg_sha256', 'detail'}:
            raise ValueError(f'Unexpected checkpoint fields for {game}: {sorted(extra)}')
        if (row['attempt'] != (previous['attempt'] + 1 if previous else 1)
                or (previous and (previous['preparation'] == 'ready'
                                  or not retryable_outcome(previous['preparation'])))):
            raise ValueError(f'Invalid checkpoint sequence for {game}')
        for field in ('pg_sha256', 'ehoa_sha256'):
            if previous and previous.get(field) and previous[field] != row.get(field):
                raise ValueError(f'Changed {field} for {game}')
        checkpoints[game] = row
        for rows in runs.values():
            rows.pop(game, None)
        return
    if (not previous or row['attempt'] != previous['attempt']
            or row['pg_sha256'] != previous['pg_sha256']):
        raise ValueError(f'Backend input differs from checkpoint for {game}')
    if row.get('type') == 'restore_failure':
        return  # The listed backends still need the pinned input.
    is_reference = row.get('type') == 'reference'
    prior = previous.get('reference') if is_reference else runs[row['backend']].get(game)
    if row.get('retry'):
        if (prior is None or previous['preparation'] != 'ready'
                or not retryable_outcome(prior.get('outcome', 'complete'), reference=is_reference)):
            raise ValueError(f'Invalid retry for {game}')
    elif prior is not None:
        raise ValueError(f'Duplicate record for {game}')
    if is_reference:
        if previous['preparation'] != 'ready':
            raise ValueError(f'Unexpected reference for {game}')
        previous['reference'] = row['reference']
        for rows in runs.values():
            if game in rows:
                rows[game]['reference'] = row['reference']
        return
    measurement_fields = {'game', 'attempt', 'pg_sha256', 'backend', 'retry', 'outcome', 'seconds',
                          'detail', 'peak_rss_mib', 'returncode', 'final_pair', 'parameters',
                          'pairs_used', 'start_winner', 'won'}
    if row['backend'] in FLOOR_STATS_SCOPE:
        floor_fields = {'floored_vertices', 'floor_seconds', 'floor_stats_scope'}
        measurement_fields.update(floor_fields)
        if row['outcome'] in ('complete', 'partial') or floor_fields.intersection(row):
            count, seconds = row.get('floored_vertices'), row.get('floor_seconds')
            scope = FLOOR_STATS_SCOPE[row['backend']]
            if (type(count) is not int or count < 0 or type(seconds) not in (int, float)
                    or not 0 <= seconds < float('inf') or row.get('floor_stats_scope', scope) != scope):
                raise ValueError(f'Invalid prefix floor stats for {game}, {row["backend"]}')
            # Earlier journals used the same backend-specific scopes implicitly.
            row = row | {'floor_stats_scope': scope}
    scc = SKIP_CHAIN.get(row['backend']) == 'skip-chain-scc'
    if scc:
        measurement_fields.add('scc_probe')
        if row['outcome'] != 'complete':
            measurement_fields.add('schedule_bounds')
    if extra := row.keys() - measurement_fields:
        raise ValueError(f'Unexpected backend fields for {game}: {sorted(extra)}')
    rows = runs[row['backend']]
    complete = row['outcome'] == 'complete'
    needs_pair = complete and row['backend'] not in ZIELONKA
    if (needs_pair != (row['final_pair'] is not None)
            or (previous['preparation'] == 'ready' and previous.get('reference') is None)
            or (complete and (not row['pg_sha256'] or previous['preparation'] != 'ready'))):
        raise ValueError(f'Invalid measurement for {game}, {row["backend"]}')
    check_measurement(row, previous.get('vertices'), previous.get('compact_maximum'), command)
    rows[game] = row | {key: value for key, value in previous.items() if key in CHECKPOINT_METADATA}
    if 'detail' in previous:
        rows[game]['preparation_detail'] = previous['detail']


def adjudicate(runs):
    for game in set().union(*runs.values()):
        recorded = [rows[game] for rows in runs.values() if game in rows]
        complete = [r for r in recorded if r['outcome'] == 'complete']
        signatures = {(r['start_winner'], tuple(r['won'])) for r in complete}
        inputs = {(r['pg_sha256'], r.get('jobs')) for r in recorded}
        conflict = len(signatures) > 1 or len(inputs) > 1 or any(not r['pg_sha256'] for r in complete)
        for r in complete:
            ref = r['reference']
            checked = ref and ref.get('outcome', 'complete') == 'complete' and ref.get('start_winner') in ('even', 'odd')
            agrees = (ref['start_winner'] == r['start_winner'] and
                      ('won' not in ref or ref['won'] == r['won'])) if checked else None
            r['reference_agrees'] = agrees
            conflict |= agrees is False
        for r in complete:
            r['winner_check'] = ('contradiction' if conflict else 'reference' if r['reference_agrees']
                                 else 'backend agreement' if len(complete) > 1 else 'unchecked')


def reported_backends(runs, selected=(), included=BACKENDS):
    if selected:
        return {b: runs[b] for b in selected}
    return {b: rows for b, rows in runs.items() if rows or b in included}


def read_recording(path, dataset, *, strict=False, catalog=None, backends=(), snapshot=None, include_standard=True):
    """Replay committed rows. Include games with only a checkpoint in attempted_games."""
    runs = {backend: {} for backend in (*BACKENDS, *backends)}
    included = set(BACKENDS if include_standard else ())
    if snapshot is None and not path.exists():
        return None, reported_backends(runs, backends, included)
    with (path.open('rb') if snapshot is None else BytesIO(snapshot)) as stream:
        first = next((line for line in stream if line.strip()), None)
        if first is None:
            return None, reported_backends(runs, backends, included)
        header = json.loads(first)
        runs.update({b: {} for b in OPTIONAL if b in header.get('commands', {})})
        if header['schema'] not in (1, 2) or header['set'] != dataset:
            raise ValueError(f'Unexpected recording header in {path.name}')
        if catalog is not None and header.get('expected_games', len(catalog)) != len(catalog):
            raise ValueError(f'{path.name}: expected_games differs from the {dataset} release catalog')
        checkpoints = {}
        for line in stream:
            if not line.endswith(b'\n'):
                if strict:
                    raise ValueError(f'Uncommitted trailing row in {path.name}')
                break
            row = json.loads(line)
            command = header.get('commands', {}).get(row.get('backend'), ())
            if catalog is not None and 'game' in row and row['game'] not in catalog:
                raise ValueError(f'{path.name}: unknown {dataset} release member {row["game"]}')
            if header['schema'] == 2:
                apply_record(checkpoints, runs, row, command)
                if 'backend' in row:
                    # Remember the backend even if a retry clears all its outcomes.
                    included.add(row['backend'])
            else:  # Historical DOT-timed samples.
                rows = runs[row['backend']]
                if row['game'] in rows or (row['outcome'] == 'complete') != (row['final_pair'] is not None):
                    raise ValueError(f'Invalid measurement for {row["game"]}, {row["backend"]}')
                check_measurement(row, row.get('vertices'), row.get('compact_maximum'), command)
                if dataset == 'keiren' and row['game'] in OINK:
                    row['reference'] = dict(source='Oink (KEIREN.md)', start_winner='even',
                                            won=OINK[row['game']], published=row['reference'])
                rows[row['game']] = row
    adjudicate(runs)
    header['attempted_games'] = len(checkpoints) if header['schema'] == 2 else len(set().union(*runs.values()))
    return header, reported_backends(runs, backends, included)


def read_campaign(path, dataset, *, catalog, backends=(), strict=False):
    """Load notebook rows, filling priority-depth skips from the matching -deep journal."""
    supplement = path.with_stem(path.stem + '-deep')
    if not supplement.exists() or not path.exists():
        return read_recording(path, dataset, strict=strict, catalog=catalog, backends=backends)

    snapshot = path.read_bytes()
    header, runs = read_recording(path, dataset, strict=strict, catalog=catalog, snapshot=snapshot)
    deep, replacements = read_recording(supplement, dataset, strict=True, catalog=catalog)
    if not header or not deep or deep.get('only_skipped_in_sha256') != sha256(snapshot).hexdigest():
        raise ValueError(f'{supplement.name} does not match {path.name}')
    for backend, rows in replacements.items():
        for game, row in rows.items():
            old = runs.get(backend, {}).get(game)
            if old is None or old['outcome'] != 'priority depth limit':
                raise ValueError(f'No priority depth limit for {game}, {backend} in {path.name}')
            if row['preparation'] == 'ready' and old['pg_sha256'] and old['pg_sha256'] != row['pg_sha256']:
                raise ValueError(f'Changed PG digest for {game}, {backend} in {supplement.name}')
            runs[backend][game] = row
    adjudicate(runs)
    header['supplements'] = {supplement.name: deep}
    return header, {b: runs.get(b, {}) for b in backends} if backends else runs


def summary(rows):
    counts = Counter(r['outcome'] for r in rows.values())
    checks = Counter(r['winner_check'] for r in rows.values() if r['outcome'] == 'complete')
    return [len(rows), counts['complete'], len(rows) - counts['complete'],
            checks['contradiction'], checks['backend agreement'], checks['unchecked']]


def outcomes(rows, expected):
    raw = Counter(r['outcome'] for r in rows.values())
    solved, partial, timeout = raw['complete'], raw['partial'], raw['timeout']
    failed = len(rows) - solved - partial - timeout
    conversion = sum(n for o, n in raw.items() if o.startswith('conversion ') or o == 'unsupported acceptance')
    memory = raw['out of memory'] + raw['input memory limit']
    return {'Recorded': len(rows), 'Solver runs': sum(r.get('seconds') is not None for r in rows.values()),
            'Solved': solved - sum(r.get('winner_check') == 'contradiction' for r in rows.values()),
            'Partial': partial, 'Timeout': timeout, 'Failed': failed,
            'Conversion': conversion, 'Memory': memory, 'Crash': raw['crash'],
            'Other failures': failed - conversion - memory - raw['crash'], 'Missing': expected - len(rows)}


def campaign_status(dataset, catalog, attempted, runs):
    expected = len(catalog)
    complete = attempted == expected and all(rows.keys() == catalog for rows in runs.values())
    status = 'Campaign coverage complete' if complete else 'Incomplete campaign'
    recorded = sum(map(len, runs.values()))
    message = (f'{SETS[dataset]}: {status}. {attempted:,} of {expected:,} games attempted, '
               f'{recorded:,} of {expected * len(runs):,} backend outcomes recorded.')
    return complete, message


def histogram(rows, games):
    return Counter(tuple(rows[g]['final_pair']) for g in games
                   if rows[g]['final_pair'] and rows[g]['winner_check'] != 'contradiction')


def visited_maxima(rows):
    """Separate coordinate maxima over the same completions as the endpoint maps."""
    maxima = []
    for row in rows.values():
        if not row['final_pair'] or row['winner_check'] == 'contradiction':
            continue
        endpoint = tuple(row['final_pair'])
        if row['backend'] in PLAIN_PM:
            # Ratio-ordered PM emits only its endpoint. Replay its bounded integer-ratio heap.
            t_cap = sum(row['won']).bit_length() - 1
            k_cap = min(t_cap + 2, row['parameters']['odd']['depth'] + 1)
            order = ratio_order(k_cap, max(1, t_cap))
            pairs = order[:order.index(endpoint) + 1]
        elif row['pairs_used']:
            pairs = row['pairs_used']
        elif row['backend'] == 'lifting-sym-lexicographic':
            pairs = lexicographic_order(*endpoint, sum(row['won']).bit_length() - 1)
        else:
            pairs = [endpoint]
        k = max(pair[0] for pair in pairs)
        t = max(pair[1] for pair in pairs)
        maxima.append((k, t))
    return (max(k for k, _ in maxima), max(t for _, t in maxima)) if maxima else (None, None)


def pair_notes(runs, counts):
    for name, cells in counts.items():
        if cells:
            pair, n = cells.most_common(1)[0]
            yield f'{LABELS[name]} finished most often at {pair}, on {n:,} of {cells.total():,} solves.'

    ad, pm = ITERATIVE
    examples = []
    for game in runs[ad].keys() & runs[pm].keys():
        a, p = runs[ad][game], runs[pm][game]
        if (a['final_pair'] and p['final_pair'] and a['final_pair'] != p['final_pair']
                and 'contradiction' not in (a['winner_check'], p['winner_check'])):
            ka, ta = a['final_pair']
            kp, tp = p['final_pair']
            examples.append((abs(ta - tp), abs(ka - kp), game))
    if examples:
        _, _, game = max(examples)
        a, p = (tuple(runs[b][game]['final_pair']) for b in ITERATIVE)
        yield f'On `{game}`, AD+iter finished at {a} and PM+iter at {p}.'


def heatmap(title, counts, k_max, t_max, scale, *, signed=False, unsolved=None):
    cell = '<td style="text-align:center;min-width:2.1em;background:{};color:{}">{}</td>'
    parts = ['<table style="border-collapse:separate;text-align:center">',
             f'<caption>{escape(title)} · search endpoint</caption>',
             '<thead><tr><th>Endpoint k &#8593; / t &#8594;</th>',
             *(f'<th>{t}</th>' for t in range(t_max + 1)), '</tr></thead><tbody>']
    for k in range(k_max, 0, -1):
        parts.append(f'<tr><th>{k}</th>')
        for t in range(t_max + 1):
            n = counts[k, t]
            # Square-root scaling keeps singleton cells visible next to frequent pairs.
            fraction = (abs(n) / max(scale, 1)) ** 0.5
            light = 98 - 64 * fraction
            hue = 18 if n < 0 else 210
            color = f'hsl({hue},65%,{light:.1f}%)' if n else '#f4f4f4'
            ink = '#fff' if light < 53 else '#202830' if n else '#70757a'
            parts.append(cell.format(color, ink, f'{n:+d}' if signed and n else n))
        parts.append('</tr>')
    parts.append('</tbody>')
    if unsolved is not None:
        parts.append('<tfoot>')
        for label, n in unsolved.items():
            parts.append(f'<tr><th scope="row">{escape(label)}</th><td colspan="{t_max + 1}">{n}</td></tr>')
        parts.append('</tfoot>')
    return ''.join([*parts, '</table>'])
