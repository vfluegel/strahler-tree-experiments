"""Fixed-host lower bounds and solve witnesses from the notebook recordings."""

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
DOMINATED = 'dominated by recorded solve'
MEMORY = 'memory (preflight)'


@lru_cache(maxsize=None)
def host_size(k, t, height, nodes=True):
    """Count nodes or leaves without materializing either U or its V forest."""
    previous = {}
    for h in range(1, height + 1):
        current = {}
        for a in range(1, min(h, k) + 1):
            # Descendants in V are two copies of the previous forest and a middle U.
            forest = h - 1 if nodes else 1
            for b in range(t + 1):
                if a == 1 or b == 0:
                    current[a, b] = h if nodes else 1
                else:
                    forest = 2 * forest + previous[a - 1, b]
                    current[a, b] = (forest + int(nodes) if a == h else
                                     2 * forest + previous[a, b] + int(nodes))
        previous = current
    return previous[k, t]


def host_bytes(game, backend, k, t):
    if backend.startswith('PM'):
        # The first player's active domain is nonempty. pm_lift allocates bits and levels.
        stride = max(1, min(k, game['PM_k_max'][0]) - 1 + t)
        return (game['vertices'] + 2) * stride * (1 + struct.calcsize('i'))
    # ad_sym retains both input hosts while allocating its own nodes and positions.
    node = struct.calcsize('@Q7N0Q')
    position = struct.calcsize('@i?QN0Q')
    copies = 2 if backend.startswith('AD-sym') else 1
    return copies * (node + 3 * position) * sum(host_size(min(k, h), t, h) for h in game['AD_height'])


@lru_cache(maxsize=None)
def table_schedule(order, height, k_max, t_max):
    # Reuse the generator that produced the native tables and ratio heap order.
    sys.path.insert(0, str(ROOT / 'scripts'))
    try:
        from gen_host_order import monotone_prefix, ratio_order
    finally:
        sys.path.pop(0)
    cells = [(k, t) for k in range(1, min(6, height, k_max) + 1)
             for t in range(min(6, t_max) + 1)]
    cells.sort(key=lambda p: (host_size(*p, height, nodes=False), *p))
    prefix = (monotone_prefix(cells, k_max, t_max) if order == 'monotone-tab' else
              cells + [(k, 0) for k in range(7, k_max + 1)])
    return list(dict.fromkeys([*prefix, *ratio_order(k_max, t_max)]))


def required_k(row, pair, game, fixed, search):
    if fixed or not row['backend'].endswith('+iter'):
        stages = [pair]
    elif search in ('table', 'monotone-tab'):
        pm = row['backend'].startswith('PM')
        height = max(game['PM_depth']) + 1 if pm else max(game['AD_height'])
        cap = max(game['PM_k_max'] if pm else game['AD_k_max'])
        schedule = table_schedule(search, height, cap, game['t_max'])
        stages = schedule[:schedule.index(tuple(pair)) + 1]
    elif row.get('round_pairs'):
        stages = [*row['round_pairs'], pair]
    elif search in ('lexicographic', 'boundary'):
        # k never decreases during the lexicographic traversal.
        return pair[0]
    else:
        return None  # Adaptive shaving without a recorded or reconstructible history.
    return max(k if t else 1 for k, t in stages)


MU_RECORDINGS = ('results-60s.json', 'adaptive-3600s.json')


def mu_witness_sources(directory):
    sources = {}
    for name in MU_RECORDINGS:
        path = directory / name
        if path.is_file():
            raw = path.read_bytes()
            if json.loads(raw)['complete']:
                sources[name] = hashlib.sha256(raw).hexdigest()
    return sources


def recorded_solves(directory, games, source_hashes=None):
    """Index shipped evidence by fixture hash, backend and exact shaving policy."""
    nester = directory.name == 'nester'
    sources = [('table-orders-canonical-60s.json' if nester else 'results-60s.json', None)]
    if nester:
        sources.extend([('fixed-pair-maps-600s.json', 'fixed'), ('fixed-pair-pm-600s.json', 'fixed'),
                        ('boundary-results-1800s.json', 'boundary'), ('lexicographic-simd-600s.json', 'lexicographic'),
                        ('ratio-results-600s.json', 'ratio')])
    mu = directory.name == 'nester-mu'
    if mu:
        if source_hashes is None:
            source_hashes = mu_witness_sources(directory)
        if not isinstance(source_hashes, dict) or not set(source_hashes) <= set(MU_RECORDINGS):
            raise ValueError('Unknown Nester-mu witness recording')
        sources = [(name, None) for name in MU_RECORDINGS if name in source_hashes]
    games = {g['id']: g for g in games}
    found = {}
    for filename, search in sources:
        raw = (directory / filename).read_bytes()
        doc = json.loads(raw)
        digest = hashlib.sha256(raw).hexdigest()
        if source_hashes is not None and (digest != source_hashes[filename] or
                doc['complete'] is not True or doc['family'] != directory.name):
            raise ValueError(f'Witness recording mismatch: {filename}')
        groups = ('fixed_rows', 'followup_rows', 'rows')
        if mu:
            # Validate the same bytes whose hash will identify each witness.
            from family_benchmarks import manifest, validate_document
            if doc['pairs'] is not None or not doc['orders'] or not set(doc['orders']) <= {'table', 'monotone-tab'}:
                raise ValueError(f'Expected an adaptive table recording: {filename}')
            validate_document(manifest(directory.name, doc['games']), doc, directory, {}, {})
        else:
            groups += ('validation_rows',)  # Keiren's separate fixed validation probes.
        for group in groups:
            for i, row in enumerate(doc.get(group, [])):
                game = games.get(row.get('game', f"Nester-{row.get('n')}"))
                if not game or row['outcome'] not in ('solved', 'complete'):
                    continue
                fixture = (doc['fixtures'][game['file']] if search else doc['fixture_sha256'][game['id']])
                if fixture != game['sha256']:
                    raise ValueError(f'Fixture mismatch in {filename}: {game["id"]}')
                if (row.get('native_verification') is False or ('unresolved' in row and
                        (row['unresolved'] or sum(row['won']) != game['vertices']))):
                    raise ValueError(f'Inconsistent recorded solve in {filename} {group}/{i}')
                pair = row.get('final_pair') or [row['k'], row['t']]
                fixed = group != 'rows' or search == 'fixed'
                k = required_k(row, pair, game, fixed, row.get('order') or search)
                if k is None:
                    continue
                key = game['id'], row['backend']
                if key not in found or k < found[key]['required_k']:
                    found[key] = dict(file=filename, sha256=digest, row=f'{group}/{i}',
                                      pair=pair, required_k=k)
    return found


def memory_plan(game, backend, k, t, memory_gib):
    size = host_bytes(game, backend, k, t)
    decision = dict(estimated_host_bytes=size)
    if size > memory_gib * 1024**3:
        decision.update(outcome=MEMORY, memory_preflight=MEMORY)
    return decision


def pair_plan(directory, games, explicit, memory_gib, source_hashes=None):
    solves = recorded_solves(directory, games, source_hashes)
    plan = {}
    for game in games:
        for (game_id, backend), pairs in explicit.items():
            if game_id != game['id']:
                continue
            witness = solves.get((game_id, backend))
            for k, t in pairs:
                decision = memory_plan(game, backend, k, t, memory_gib)
                if t == game['t_max'] and witness and witness['required_k'] <= k:
                    decision.update(outcome=DOMINATED, source=witness)
                plan[game_id, backend, k, t] = decision
    return plan
