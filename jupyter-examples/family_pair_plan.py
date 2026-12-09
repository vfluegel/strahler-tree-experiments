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
    table_k = min(6, height, k_max) if height <= 1000 else 0
    cells = [(k, t) for k in range(1, table_k + 1)
             for t in range(min(6, t_max) + 1)]
    cells.sort(key=lambda p: (host_size(*p, height, nodes=False), *p))
    prefix = (cells + [(k, 0) for k in range(table_k + 1, k_max + 1)] if order == 'table' else
              monotone_prefix(cells, k_max, t_max))
    tail = ratio_order(k_max, t_max) if t_max else []
    if order == 'skip-chain-tab':
        tail = [pair for pair in tail if pair[0] > 1]
    return list(dict.fromkeys([*prefix, *tail]))


def required_k(row, pair, game, fixed, search):
    if fixed or not row['backend'].endswith('+iter'):
        stages = [pair]
    elif search in ('table', 'monotone-tab', 'skip-chain-tab'):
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


CABP_HEAD = '4936190fc865ad61db35fc3f9ed65bdbc5d11774'
CABP_PARENT = '3f7b033a642664935978692575c859938041e6d7'
HOST_DIAGNOSTICS = '0e5a0314aba5fa8dfe3cf07af065f6feacaf3cde3d024187338cc8a9490c4b3a'


def pm_kernel(stamp):
    # The native diff from 8abf303 to 4936190 touches only pg2adot_command.c.
    if (stamp.get('source_commit') == '8abf303197963035b8a107d22a8a4d71ee983d46' and
            stamp.get('patch_sha256') == '1318643c3f5bdcea368bc6036a46f670b317f4b2043f0afc4607e97bdea17878'):
        return 'canonical-prefix'
    # These audited commits pin both scalar and SIMD. The optional patch changes AD diagnostics only.
    if stamp.get('patch_sha256') in (hashlib.sha256(b'').hexdigest(), HOST_DIAGNOSTICS,
                                     '94a07510d2347b1763169f5fc5f8b6bcb883a46ad32c7cc0e7b68921291e2f16',
                                     '05861362ec966f4a7b9ae759d19036db2e58a104cfaa597f6cbda021af67a064'):
        return {CABP_HEAD: 'canonical-prefix', CABP_PARENT: 'pre-canonical-prefix'}.get(
            stamp.get('source_commit'), 'unspecified')
    return 'unspecified'


def recorded_solves(directory, games, source_hashes=None, *, pm_stamp=None, witness_dir=None):
    """Index shipped evidence by fixture hash, backend and exact shaving policy."""
    use_pm = pm_kernel(pm_stamp or {}) == 'canonical-prefix'
    nester = directory.name == 'nester'
    sources = [('table-orders-canonical-60s.json' if nester else 'results-60s.json', None)]
    if nester:
        sources.extend([('fixed-pair-maps-600s.json', 'fixed'), ('fixed-pair-pm-600s.json', 'fixed'),
                        ('boundary-results-1800s.json', 'boundary'), ('lexicographic-simd-600s.json', 'lexicographic'),
                        ('ratio-results-600s.json', 'ratio')])
    mu = directory.name == 'nester-mu'
    if mu:
        if source_hashes is None:
            source_hashes = mu_witness_sources(witness_dir or directory)
        if not isinstance(source_hashes, dict) or not set(source_hashes) <= set(MU_RECORDINGS):
            raise ValueError('Unknown Nester-mu witness recording')
        sources = [(name, None) for name in MU_RECORDINGS if name in source_hashes]
    games = {g['id']: g for g in games}
    found = {}
    for filename, search in sources:
        source = directory / filename
        if mu and witness_dir and (witness_dir / filename).is_file():
            source = witness_dir / filename
        raw = source.read_bytes()
        doc = json.loads(raw)
        digest = hashlib.sha256(raw).hexdigest()
        if source_hashes is not None and (digest != source_hashes[filename] or
                doc['complete'] is not True or doc['family'] != directory.name):
            raise ValueError(f'Witness recording mismatch: {filename}')
        stamp = doc.get('build_provenance', {}).get('pg2pmdot', {})
        # The shipped canonical table predates per-binary stamps. Pin those exact bytes.
        canonical_pm = (digest == 'c7f39d78a4716e7a7704aa04523c6e8a9ea538e93034a4212517a4461b108d52' or
                        (pm_kernel(stamp) == 'canonical-prefix' and stamp.get('sha256') and
                         stamp['sha256'] == doc.get('binary_sha256', {}).get('pg2pmdot')))
        groups = ('fixed_rows', 'followup_rows', 'rows')
        if mu:
            # Validate the same bytes whose hash will identify each witness.
            from family_benchmarks import manifest, validate_document
            orders = {'table', 'monotone-tab', 'skip-chain-tab'}
            if doc['pairs'] is not None or not doc['orders'] or not set(doc['orders']) <= orders:
                raise ValueError(f'Expected an adaptive table recording: {filename}')
            validate_document(manifest(directory.name, doc['games']), doc, directory, {}, {})
        else:
            groups += ('validation_rows',)  # Keiren's separate fixed validation probes.
        for group in groups:
            for i, row in enumerate(doc.get(group, [])):
                game = games.get(row.get('game', f"Nester-{row.get('n')}"))
                if not game or row['outcome'] not in ('solved', 'complete'):
                    continue
                if row['backend'].startswith('PM') and not (use_pm and canonical_pm):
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


def pair_plan(directory, games, explicit, memory_gib, source_hashes=None, *, pm_stamp=None, witness_dir=None):
    solves = recorded_solves(directory, games, source_hashes, pm_stamp=pm_stamp, witness_dir=witness_dir)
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
