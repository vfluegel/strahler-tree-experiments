"""Offline summaries of the final host pairs in kt_heatmap.py recordings."""
from collections import Counter
from html import escape
import json

LABELS = {'lifting': 'AD', 'pm-strahler': 'PM', 'lifting-adaptive+iter': 'AD adaptive + iter',
          'pm-strahler-adaptive+iter': 'PM adaptive + iter'}
SETS = {'keiren': 'Keiren', 'syntcomp': 'SYNTCOMP 2026'}
COMPARISONS = [('lifting', 'pm-strahler'), ('lifting-adaptive+iter', 'pm-strahler-adaptive+iter')]


# KEIREN.md records upstream Oink's start winner and winning counts on these members.
OINK = {'mlsolver/games/FLCTLStarLimitClosuren=1.gm': [148284, 26383],
        'mlsolver/games/FLCTLStarLimitClosuren=1_compact.gm': [8276, 1309]}


def retryable_outcome(outcome, *, reference=False):
    if outcome == 'partial':
        return reference
    return outcome not in ('complete', 'unsupported acceptance', 'input memory limit', 'priority depth limit')


def apply_record(checkpoints, runs, row):
    if row.get('type') == 'archive_error':
        return
    game = row['game']
    previous = checkpoints.get(game)
    if row.get('type') == 'game':
        if row['attempt'] != (previous['attempt'] + 1 if previous else 1):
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
    rows = runs[row['backend']]
    if ((row['outcome'] == 'complete') != bool(row['final_pair'])
            or (previous['preparation'] == 'ready' and previous.get('reference') is None)
            or (row['final_pair'] and (not row['pg_sha256'] or previous['preparation'] != 'ready'))):
        raise ValueError(f'Invalid measurement for {game}, {row["backend"]}')
    rows[game] = previous | row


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


def read_recording(path, dataset, *, strict=False):
    """Replay committed rows. Include games with only a checkpoint in attempted_games."""
    runs = {backend: {} for backend in LABELS}
    if not path.exists():
        return None, runs
    with path.open('rb') as stream:
        first = next((line for line in stream if line.strip()), None)
        if first is None:
            return None, runs
        header = json.loads(first)
        if header['schema'] not in (1, 2) or header['set'] != dataset:
            raise ValueError(f'Unexpected recording header in {path.name}')
        checkpoints = {}
        for line in stream:
            if not line.endswith(b'\n'):
                if strict:
                    raise ValueError(f'Uncommitted trailing row in {path.name}')
                break
            row = json.loads(line)
            if header['schema'] == 2:
                apply_record(checkpoints, runs, row)
            else:  # Historical DOT-timed samples.
                rows = runs[row['backend']]
                if row['game'] in rows or (row['outcome'] == 'complete') != bool(row['final_pair']):
                    raise ValueError(f'Invalid measurement for {row["game"]}, {row["backend"]}')
                if dataset == 'keiren' and row['game'] in OINK:
                    row['reference'] = dict(source='Oink (KEIREN.md)', start_winner='even',
                                            won=OINK[row['game']], published=row['reference'])
                rows[row['game']] = row
    adjudicate(runs)
    header['attempted_games'] = len(checkpoints) if header['schema'] == 2 else len(set().union(*runs.values()))
    return header, runs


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
            'Solved': solved, 'Partial': partial, 'Timeout': timeout, 'Failed': failed,
            'Conversion': conversion, 'Memory': memory, 'Crash': raw['crash'],
            'Other failures': failed - conversion - memory - raw['crash'], 'Missing': expected - len(rows)}


def campaign_status(dataset, expected, attempted, runs):
    complete = attempted == expected and all(len(rows) == expected for rows in runs.values())
    status = 'Campaign coverage complete' if complete else 'Incomplete campaign'
    recorded = sum(map(len, runs.values()))
    message = (f'{SETS[dataset]}: {status}. {attempted:,} of {expected:,} games attempted, '
               f'{recorded:,} of {expected * len(runs):,} backend outcomes recorded.')
    return complete, message


def histogram(rows, games):
    return Counter(tuple(rows[g]['final_pair']) for g in games
                   if rows[g]['final_pair'] and rows[g]['winner_check'] != 'contradiction')


def pair_notes(runs, counts):
    for ad, pm in COMPARISONS:
        sentences = []
        for b in (ad, pm):
            if counts[b]:
                pair, n = counts[b].most_common(1)[0]
                total = counts[b].total()
                if b == ad:
                    sentences.append(f'{LABELS[b]} finished most often at {pair}, on {n:,} of {total:,} solves.')
                else:
                    sentences.append(f'For {LABELS[b]} the busiest cell was {pair}, with {n:,} of {total:,}.')
        if not sentences:
            continue
        # Report the widest observed t gap on a shared solve; break ties by k and then path.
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
            a, p = (tuple(runs[b][game]['final_pair']) for b in (ad, pm))
            sentences.append(f'On `{game}`, AD finished at {a} and PM at {p}.')
        yield ' '.join(sentences)


def heatmap(title, counts, k_max, t_max, scale, *, signed=False, unsolved=None):
    cell = '<td style="text-align:center;min-width:2.1em;background:{};color:{}">{}</td>'
    parts = [f'<table style="border-collapse:separate;text-align:center"><caption>{escape(title)}</caption>',
             '<thead><tr><th>k &#8593; / t &#8594;</th>',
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
