"""Check the full-game k=2 bound. Pass a native round report to compare all shaves."""
from collections import deque
import json
from pathlib import Path
import sys

with open(sys.argv[1]) as fixture:
    count = int(fixture.readline().split()[1].rstrip(';'))
    if count <= 0:
        raise ValueError('Expected a nonempty parity game')
    owner = bytearray(count)
    priority = bytearray(count)
    successors = [None] * count
    predecessors = [[] for _ in range(count)]
    seen = 0
    for index, line in enumerate(fixture):
        vertex, raw_priority, parity, edges, *_ = line.split(maxsplit=4)
        if int(vertex) != index or index >= count:
            raise ValueError(f'Unexpected vertex {vertex} at index {index} (declared count {count})')
        seen += 1
        owner[index] = int(parity)
        priority[index] = {0: 0, 3: 1, 4: 2}[int(raw_priority)]
        successors[index] = [int(edge) for edge in edges.rstrip(';').split(',')]
        for target in successors[index]:
            if not 0 <= target < count:
                raise ValueError(f'Edge {index} -> {target} leaves the game')
            predecessors[target].append(index)
if seen != count:
    raise ValueError(f'Expected {count} vertices, read {seen}')
for vertex, outgoing in enumerate(successors):
    if priority[vertex] != 0:
        for target in outgoing:
            if priority[target] != 0:
                raise ValueError(f'Priority-zero premise fails on edge {vertex} -> {target}')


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
            if not (any if owner[vertex] == player else all)(lower):
                raise ValueError(f'Player {player} attractor rank {rank} fails at vertex {vertex}')
        elif rank < 0:
            outside = (ranks[target] < 0 for target in outgoing if active[target])
            if not (all if owner[vertex] == player else any)(outside):
                raise ValueError(f'Player {player} attractor complement fails at vertex {vertex}')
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
        if active_degrees[v] == 0:
            raise ValueError(f'Round {number}: vertex {v} has no active successor')
    even_reaches_2 = attractor(0, (v for v in vertices if priority[v] == 2), active, active_degrees)
    safe = [v for v in vertices if even_reaches_2[v] < 0]
    odd_reaches_safe = attractor(1, safe, active, active_degrees)
    bound = {v for v in vertices if odd_reaches_safe[v] >= 0}
    if len(sys.argv) == 2:
        print(f'Full game: active={len(vertices)} safe={len(safe)} Odd attractor to safe={len(bound)}')
        break
    even, odd = round['trees']
    if even['tree'] or even['attracted']:
        raise ValueError(f'Round {number}: unexpected Even certificate or attraction')
    if odd['shaved'] or even['shaved']:
        raise ValueError(f'Round {number}: unexpected preliminary shave')
    shaved = set(leaves(odd['tree'])) | set(odd['attracted'])
    print(f'Round {number}: active={len(vertices)} safe={len(safe)} '
          f'Odd attractor to safe={len(bound)} native shaved={len(shaved)} '
          f'exact_match={bound == shaved}', flush=True)
    if excess := shaved - bound:
        raise ValueError(f'Round {number}: shaved vertex {min(excess)} lies outside the Odd attractor')
    for v in shaved:
        active[v] = 0
else:
    if any(active):
        raise ValueError(f'After {len(rounds)} rounds vertex {active.index(1)} is still active')
