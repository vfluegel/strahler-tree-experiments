"""Offline summaries of the final host pairs in kt_heatmap.py recordings."""
from collections import Counter
from html import escape
import json

LABELS = {'lifting': 'AD', 'pm-strahler': 'PM', 'lifting-adaptive+iter': 'AD adaptive + iter',
          'pm-strahler-adaptive+iter': 'PM adaptive + iter'}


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


def read_recording(path, dataset):
    with path.open('rb') as stream:
        header = json.loads(next(stream))
        if header['schema'] not in (1, 2) or header['set'] != dataset:
            raise ValueError(f'Unexpected recording header in {path.name}')
        runs = {backend: {} for backend in LABELS}
        checkpoints = {}
        for line in stream:
            if not line.endswith(b'\n'):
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
    return header, runs


def summary(rows):
    counts = Counter(r['outcome'] for r in rows.values())
    checks = Counter(r['winner_check'] for r in rows.values() if r['outcome'] == 'complete')
    return [len(rows), counts['complete'], len(rows) - counts['complete'],
            checks['contradiction'], checks['backend agreement'], checks['unchecked']]


def histogram(rows, games):
    return Counter(tuple(rows[g]['final_pair']) for g in games
                   if rows[g]['final_pair'] and rows[g]['winner_check'] != 'contradiction')


def heatmap(title, counts, k_max, t_max, scale, *, signed=False):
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
    return ''.join([*parts, '</tbody></table>'])
