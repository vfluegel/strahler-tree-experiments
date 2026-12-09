"""Check the full-game k=2 bound. Pass a native round report to compare all shaves."""
from collections import deque
import json
from pathlib import Path
import sys

with open(sys.argv[1]) as fixture:
    count = int(fixture.readline().split()[1].rstrip(';'))
    owner = bytearray(count)
    priority = bytearray(count)
    successors = [None] * count
    predecessors = [[] for _ in range(count)]
    for index, line in enumerate(fixture):
        vertex, raw_priority, parity, edges, *_ = line.split(maxsplit=4)
        assert int(vertex) == index
        owner[index] = int(parity)
        priority[index] = {0: 0, 3: 1, 4: 2}[int(raw_priority)]
        successors[index] = [int(edge) for edge in edges.rstrip(';').split(',')]
        for target in successors[index]:
            predecessors[target].append(index)
assert index + 1 == count
assert all(priority[target] == 0 for vertex, outgoing in enumerate(successors)
           if priority[vertex] != 0 for target in outgoing)


def attractor(player, targets, active, active_degrees):
    remaining = active_degrees.copy()
    ranks = [-1] * count
    pending = deque(targets)
    for vertex in pending:
        ranks[vertex] = 0
    while pending:
        target = pending.popleft()
        for vertex in predecessors[target]:
            if active[vertex] and ranks[vertex] < 0:
                remaining[vertex] -= 1
                if owner[vertex] == player or remaining[vertex] == 0:
                    ranks[vertex] = ranks[target] + 1
                    pending.append(vertex)
    for vertex, outgoing in enumerate(successors):
        if not active[vertex]:
            continue
        rank = ranks[vertex]
        if rank > 0:
            lower = (0 <= ranks[target] < rank for target in outgoing if active[target])
            assert (any if owner[vertex] == player else all)(lower)
        elif rank < 0:
            outside = (ranks[target] < 0 for target in outgoing if active[target])
            assert (all if owner[vertex] == player else any)(outside)
    return ranks


def leaves(node):
    if node is not None:
        yield from node['vertices'] or []
        for edge in node['children']:
            yield from leaves(edge['node'])


rounds = json.loads(Path(sys.argv[2]).read_bytes())['rounds'] if len(sys.argv) > 2 else [None]
active = bytearray([1]) * count
print(f'Vertices={count}, priorities={{0,1,2}}, each cycle contains priority 0', flush=True)
for number, round in enumerate(rounds, 1):
    vertices = [v for v in range(count) if active[v]]
    active_degrees = [0] * count
    for v in vertices:
        active_degrees[v] = sum(active[target] for target in successors[v])
        assert active_degrees[v] > 0
    even_reaches_2 = attractor(0, (v for v in vertices if priority[v] == 2), active, active_degrees)
    safe = [v for v in vertices if even_reaches_2[v] < 0]
    odd_reaches_safe = attractor(1, safe, active, active_degrees)
    bound = {v for v in vertices if odd_reaches_safe[v] >= 0}
    if round is None:
        print(f'Full game: active={len(vertices)} safe={len(safe)} Odd attractor to safe={len(bound)}')
        break
    even, odd = round['trees']
    assert not even['tree'] and not even['attracted']
    assert not odd['shaved'] and not even['shaved']
    shaved = set(leaves(odd['tree'])) | set(odd['attracted'])
    print(f'Round {number}: active={len(vertices)} safe={len(safe)} '
          f'Odd attractor to safe={len(bound)} native shaved={len(shaved)} '
          f'exact_match={bound == shaved}', flush=True)
    assert shaved <= bound
    for v in shaved:
        active[v] = 0
else:
    assert not any(active)
