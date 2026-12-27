"""Minimum index by enumerating the legal children of each decomposition."""
import bz2
from functools import cache
from itertools import combinations
import json
from pathlib import Path
import random
import resource
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from find_disagreements import game_text, random_game
from incremental_t import attractor, compact
from paper_bench.check import shape
from paper_bench.inputs import read_pg


def minimum(game, region, player):
    if not region:
        return 0

    def children(g, d):
        if not g:
            yield ()
            return
        low = [v for v in g if game[v][0] <= d - 2]
        for size in range(1, len(low) + 1):
            for vertices in combinations(low, size):
                trap = frozenset(vertices)
                for v in trap:
                    _, owner, edges = game[v]
                    moves = set(edges) & g
                    if not (moves & trap if owner == player else moves <= trap):
                        break
                else:
                    index = tree(trap, d - 2)
                    if index is not None:
                        rest = g - attractor(game, g, g, trap, player)
                        for suffix in children(rest, d):
                            yield (index, *suffix)

    @cache
    def tree(x, d):
        head = {v for v in x if game[v][0] == d}
        rest = x - attractor(game, x, x, head, player)
        best = None
        for indices in children(rest, d):
            largest = max(indices, default=1)
            index = largest + (indices.count(largest) > 1)
            best = index if best is None else min(best, index)
        return best

    d = max(row[0] for row in game)
    return tree(frozenset(region), d + (d % 2 != player))


def main(binary, numbers):
    def check(game):
        text = game_text(game)
        doc = json.loads(subprocess.check_output([binary, '--algorithm=exact', '--format=json'],
                                                 input=text, text=True, timeout=30))
        assert doc['algorithm'] == 'exact' and doc['complete']
        d = max(row[0] for row in compact(game))
        expected = []
        for p in (0, 1):
            # pg2adot verifies the partition and both trees before writing JSON.
            index = minimum(game, doc['regions'][p], p)
            if index:
                assert doc['trees'][p]['h'] == d + (d % 2 != p), (game, doc, p)
            assert shape(doc['trees'][p])['strahler'] == index, (game, doc, p, index)
            assert doc['metrics']['trees'][p]['strahler'] == index, (game, doc, p, index)
            expected.append(index)
        even, odd = map(len, doc['regions'])
        line = subprocess.check_output([numbers], input=text, text=True, timeout=30)
        assert line == (f'n={len(game)} |W0|={even} |W1|={odd} P0={expected[0]} '
                        f'P1={expected[1]} game={max(expected)}\n'), (game, line, expected)
        return expected

    def dual(game):
        return [(d + 1, 1 - owner, edges) for d, owner, edges in game]

    # Jurdziński's seven-vertex example has a Zielonka tree of index 3.
    seven = [(0, 1, [0]), (1, 1, [0]), (0, 1, [2, 1]), (3, 1, [0]),
             (0, 1, [4, 3]), (1, 1, [4]), (0, 1, [6, 5])]
    graph, _, _ = read_pg(ROOT / 'tests/games/shave_strahler_three.pg')
    three = [graph[v] for v in range(len(graph))]
    # The isolated high loop reaches its final size at k=1 in either colour.
    mixed = seven[:3] + [(3, 1, [3])]
    for game, expected in [(seven, [2, 0]), (mixed, [2, 1]), (three, [3, 1])]:
        assert check(game) == expected
        assert check(dual(game)) == expected[::-1]

    # A preliminary Zielonka solve takes exponential time on recursive ladders.
    ladder = ROOT / 'jupyter-examples/recursiveladder/recursiveladder-100.gm.bz2'
    line = subprocess.check_output([numbers], input=bz2.decompress(ladder.read_bytes()), timeout=10)
    assert line == b'n=500 |W0|=0 |W1|=500 P0=0 P1=2 game=2\n', line

    rng = random.Random(217)
    for i in range(120):
        game = random_game(rng, rng.randint(2, 7), 3, 1 + i % 2)
        check(game)
        check(dual(game))

    # Removing the smallest ID at each step also exercises multi-byte deltas.
    n = 3000
    path = ''.join(f'{v} {2*(n-1-v)} 0 {min(n-1, v+1)};\n' for v in range(n))

    def small_stack():
        resource.setrlimit(resource.RLIMIT_STACK, (256 * 1024, 256 * 1024))

    stats = subprocess.run([binary, '--algorithm=exact', '--format=stats'], input=path,
                           text=True, capture_output=True, check=True, timeout=30,
                           preexec_fn=small_stack).stderr
    assert f'tree_height={n} strahler=1' in stats, stats


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
