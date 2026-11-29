#!/usr/bin/env python3
"""Compare bounded STRPM with least lifting over independently generated leaves."""

from functools import lru_cache
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import unittest

BINARY = Path(sys.argv.pop(1)).resolve()
ROOT = Path(__file__).resolve().parents[1]


PASS_COUNTERS = ('player', 'k', 't', 'lifts', 'attempts', 'probes', 'productive',
                 'root_probes', 'jumps', 'root_jumps', 'finite_jumps', 'top_jumps')


def pass_records(stderr):
    return [{k: v if k in ('backend', 'schedule', 'cutoffs') else int(v) for k, v in (word.split('=') for word in line.split()[2:])}
            for line in stderr.splitlines() if line.startswith('PM cap ')]


def paths(node, prefix=()):
    if not node['children']:
        yield prefix, node.get('vertices', [])
    for edge in node['children']:
        yield from paths(edge['node'], prefix + (edge['label'],))


@lru_cache(None)
def leaves(k, t, depth):
    value = subprocess.run(
        [str(BINARY.parent / 'genstree'), f'--strahler={k}',
         f'--log-leaves={t}', f'--height={depth + 1}', '--json'],
        capture_output=True, text=True, check=True, timeout=30)
    return [p for p, _ in paths(json.loads(value.stdout)['tree'])]


def least_labels(game, domain, player, depth):
    """A synchronous finite-chain solver, without native successor/refill code."""
    top = len(domain)
    transitions = []
    for cutoff in range(-1, depth):
        starts = {}
        for rank, leaf in enumerate(domain):
            starts.setdefault(leaf[:cutoff + 1], rank)
        beginnings = list(starts.values())
        following = dict(zip(beginnings, beginnings[1:] + [top]))
        transitions.append((
            [starts[leaf[:cutoff + 1]] for leaf in domain] + [top],
            [following[starts[leaf[:cutoff + 1]]] for leaf in domain] + [top]))
    labels = [0] * len(game)
    for _ in range(len(game) * top + 1):
        updated = []
        for v, (priority, owner, edges) in enumerate(game):
            cutoff = depth - ((priority + 1) // 2 if player else priority // 2) - 1
            transition = transitions[cutoff + 1][priority % 2 != player]
            candidates = [transition[labels[to]] for to in edges]
            best = min(candidates) if owner == player else max(candidates)
            updated.append(max(labels[v], best))
        if updated == labels:
            return labels
        labels = updated
    raise AssertionError('finite lifting did not converge')


class BoundedStrpmTests(unittest.TestCase):
    def reference_pass(self, metrics, key):
        row = metrics.get(key)
        self.assertIsNotNone(row, f'Missing cache-off reference telemetry for {key}')
        return row

    def compare(self, game, k, t, modes=('off', 'prefix', 'all'), interval='1',
                caches=('off', 'incremental', 'adaptive'), schedule='round-robin'):
        priority_map = {}
        previous = -1
        for priority in sorted({p for p, _, _ in game}):
            previous += 1 if previous % 2 != priority % 2 else 2
            priority_map[priority] = previous
        game = [(priority_map[p], o, edges) for p, o, edges in game]
        text = f'parity {len(game) - 1};\n' + ''.join(
            f'{v} {p} {o} ' + ','.join(map(str, edges)) + ';\n'
            for v, (p, o, edges) in enumerate(game))
        maximum = max(p for p, _, _ in game)
        expected = []
        domains = []
        for player in range(2):
            depth = (maximum + 1) // 2 if player == 0 else maximum // 2 + 1
            domain = leaves(min(k, depth + 1), t, depth)
            domains.append(domain)
            expected.append(least_labels(game, domain, player, depth))
        metrics = {}
        for backend in ('scalar', 'simd'):
            arms = [(mode, cache) for mode in modes
                    for cache in (('off',) if mode == 'off' or k == 1 else caches)]
            for mode, cache in arms:
                with self.subTest(k=k, t=t, backend=backend, mode=mode, cache=cache, schedule=schedule):
                    env = dict(os.environ, STRAHLER_PM_BACKEND=backend, STRAHLER_PM_CAP_SCHEDULE=schedule,
                               STRAHLER_PM_CAP_OVERFLOW=mode, STRAHLER_PM_CAP_CACHE=cache, STRAHLER_PM_CAP_METRICS='1')
                    env.pop('STRAHLER_PM_CAP_INTERVAL', None)
                    if interval is not None:
                        env['STRAHLER_PM_CAP_INTERVAL'] = interval
                    result = subprocess.run(
                        [str(BINARY), f'--k={k}', f'--t={t}', '--format=json'],
                        input=text, text=True, capture_output=True, check=True, env=env, timeout=30)
                    with self.subTest(check='telemetry'):
                        records = pass_records(result.stderr)
                        self.assertEqual([r.get('player') for r in records], [0, 1])
                        for record in records:
                            self.assertLessEqual(set(PASS_COUNTERS) | {'alloc_failures'}, record.keys())
                            self.assertEqual(record['finite_jumps'] + record['top_jumps'], record['jumps'])
                            self.assertEqual(record['alloc_failures'], 0)
                            self.assertEqual(record['schedule'], schedule)
                            key = backend, mode, record['player']
                            if cache == 'off':
                                metrics[key] = record
                            else:
                                reference = self.reference_pass(metrics, key)
                                for counter in PASS_COUNTERS:
                                    self.assertEqual(record[counter], reference[counter], (key, cache, counter))
                    value = json.loads(result.stdout)['rounds'][0]
                    finite = set()
                    for player, tree in enumerate(value['trees']):
                        domain = domains[player]
                        ranks = {leaf: i for i, leaf in enumerate(domain)}
                        actual = [len(domain)] * len(game)
                        if tree['tree'] is not None:
                            for leaf, vertices in paths(tree['tree']):
                                # k=1 uses a legacy dummy string for its sole leaf.
                                rank = 0 if len(domain) == 1 else ranks[leaf]
                                for v in vertices:
                                    actual[v] = rank
                                    finite.add(v)
                        self.assertEqual(actual, expected[player])
                    self.assertEqual(set(value['unresolved']), set(range(len(game))) - finite)

        return metrics

    def test_regression_and_asymmetric_heights(self):
        rows = (ROOT / 'examples/strpm-nonstrict-tail.pg').read_text().splitlines()[1:]
        game = [(int(p), int(o), tuple(map(int, edges.rstrip(';').split(','))))
                for _, p, o, edges in map(str.split, rows)]
        for t in (1, 2):
            self.compare(game, 2, t)
        chain = [(p, 0, (min(v + 1, 6),))
                 for v, p in enumerate((1, 1, 2, 1, 1, 3, 0))]
        self.compare(chain, 3, 1)
        self.compare(chain[:-1] + [(4, 0, (6,))], 3, 2)

    def test_delayed_escape(self):
        # An odd self-loop is attractive only until its current subtree
        # overflows; a larger-prefix escape eventually certifies an Even win.
        game = [(1, 0, (0, 1))] + [(3, 0, (v + 1,)) for v in range(1, 9)]
        game.append((4, 0, (9,)))
        for player in range(2):
            dual = [(p + player, o ^ player, edges) for p, o, edges in game]
            metrics = self.compare(dual, 3, 4, ('prefix',),
                                   caches=('off', 'traps', 'buckets', 'incremental', 'adaptive'))
            for backend in ('scalar', 'simd'):
                with self.subTest(k=3, t=4, backend=backend, mode='prefix', cache='off', player=player):
                    row = self.reference_pass(metrics, (backend, 'prefix', player))
                    self.assertGreater(row['finite_jumps'], 0)
                    self.assertEqual(row['root_jumps'], 0)
                    other = self.reference_pass(metrics, (backend, 'prefix', 1 - player))
                    self.assertGreater(other['top_jumps'], 0)

    def test_hot_cutoff_choice(self):
        # Independent strict self-loops exercise several proper levels on both hosts.
        game = [(v, v % 2, (v,)) for v in range(9)]
        for schedule in ('round-robin', 'hot'):
            metrics = self.compare(game, 3, 4, modes=('prefix', 'all'), interval=None,
                                   caches=('off', 'traps', 'buckets', 'incremental', 'adaptive'),
                                   schedule=schedule)
            for backend in ('scalar', 'simd'):
                for player in range(2):
                    with self.subTest(schedule=schedule, backend=backend, player=player):
                        row = self.reference_pass(metrics, (backend, 'prefix', player))
                        counts = [int(item.split(':')[1]) for item in row['cutoffs'].split(',')]
                        # A proper round-robin cycle can differ by at most one.
                        self.assertEqual(max(counts) - min(counts) > 1, schedule == 'hot')

    def test_root_default_interval(self):
        # The opponent's self-loop alone needs more than 64 ordinary lifts.
        game = [(1, 1, (0, 0)), (4, 0, (1,)), (3, 0, (1,))]
        metrics = self.compare(game, 3, 4, ('root',), interval=None)
        for backend in ('scalar', 'simd'):
            for player in range(2):
                with self.subTest(k=3, t=4, backend=backend, mode='root', cache='off', player=player):
                    row = self.reference_pass(metrics, (backend, 'root', player))
                    self.assertGreater(row['root_jumps'], 0)
                    self.assertEqual(row['root_jumps'], row['top_jumps'])
                    self.assertEqual(row['finite_jumps'], 0)

    def test_host_changes_and_shaving(self):
        # Zielonka's independent reference for this nonnested-host regression
        # assigns every vertex to Even (also checked by test_pm_lift).
        fixture = ROOT / 'examples/strpm-nonmonotone.pg'
        backend = os.environ.get('STRAHLER_PM_BACKEND', 'auto')
        for flags in (['--k=4', '--t=3'], ['--k=4', '--t=3', '--repeat-fixed', '--iter-shave'],
                      ['--search=table', '--iter-shave'],
                      ['--search=monotone-tab', '--iter-shave', '--initial-shave=loops']):
            document = reference = None
            for mode, cache in [('off', 'off'), *(('all', c) for c in
                                 ('off', 'traps', 'buckets', 'incremental', 'adaptive'))]:
                with self.subTest(host=flags, backend=backend, mode=mode, cache=cache):
                    env = dict(os.environ, STRAHLER_PM_CAP_OVERFLOW=mode, STRAHLER_PM_CAP_CACHE=cache,
                               STRAHLER_PM_CAP_METRICS='1', STRAHLER_PM_CAP_INTERVAL='1',
                               STRAHLER_PM_CAP_SCHEDULE='round-robin')
                    run = subprocess.run([str(BINARY), '--format=json', *flags, str(fixture)],
                                         env=env, capture_output=True, check=True, text=True, timeout=30)
                    counts = [tuple(row[k] for k in PASS_COUNTERS) for row in pass_records(run.stderr)]
                    self.assertTrue(counts)
                    if mode == 'off':
                        document = run.stdout
                    elif cache == 'off':
                        reference = counts
                    else:
                        self.assertEqual(counts, reference)
                    with self.subTest(check='cap-off stdout'):
                        self.assertIsNotNone(document, 'Missing cap-off baseline stdout')
                        self.assertEqual(run.stdout, document)
                    won = [set(), set()]
                    rounds = json.loads(run.stdout)['rounds']
                    if '--repeat-fixed' in flags:
                        self.assertEqual(len(rounds), 2)
                        self.assertEqual(len(rounds[0]['unresolved']), 22)
                        if mode == 'all':
                            second_even = pass_records(run.stderr)[2]
                            self.assertEqual((second_even['player'], second_even['active']), (0, 22))
                            self.assertGreater(second_even['finite_jumps'], 0)
                            required = {'off': (), 'traps': ('trap_updates',),
                                        'buckets': ('cache_hits', 'skipped'),
                                        'incremental': ('cache_hits', 'skipped', 'trap_updates'),
                                        'adaptive': ('bypasses', 'admissions', 'refresh_vertices', 'skipped')}
                            for counter in required[cache]:
                                with self.subTest(cache=cache, counter=counter):
                                    self.assertGreater(second_even[counter], 0)
                    for item in rounds:
                        for player, tree in enumerate(item['trees']):
                            if tree['tree']:
                                for _, vertices in paths(tree['tree']):
                                    won[player].update(vertices)
                            won[player].update(tree['shaved'] + tree['attracted'])
                    self.assertFalse(won[1])
                    self.assertEqual(won[0], set(range(44)) - set(rounds[-1]['unresolved']))
                    self.assertEqual(len(won[0]), 22 if flags == ['--k=4', '--t=3'] else 44)

    def test_small_games(self):
        rng = random.Random(713)
        for _ in range(12):
            size = rng.randrange(2, 9)
            game = [(rng.randrange(1, 6), rng.randrange(2),
                     tuple(rng.sample(range(size), rng.randrange(1, min(size, 3) + 1))))
                    for _ in range(size)]
            for k, t in ((1, 0), (1, 2), (2, 1), (2, 2), (3, 1)):
                self.compare(game, k, t)
                if k > 1:
                    self.compare(game, k, t, schedule='hot')


if __name__ == '__main__':
    unittest.main()
