"""Replay borrowed-set and label events without using result trees as state."""

from collections import deque


def vertices(node, side=True):
    if node is None:
        return set()
    return (set(node['H']) | set(node['T']) |
            (set(node['S']) if side else set()) |
            set().union(*(vertices(c) for c in node['children'])))


class Replay:
    def __init__(self):
        self.nodes = [{}, {}]
        self.labels = [None, None]
        self.levels = [{}, {}]
        self.shaves = []
        self.pm_floored_vertices = None
        self.scc_probe = False
        # Two raises describe an SCC round. A third suffices to detect extras.
        self.round_parameters = deque(maxlen=3)
        self.step = 0

    def tree(self, player, root=(), domain=None, candidate=False):
        if self.labels[player] is None:
            def visit(path):
                node = self.nodes[player].get(path)
                if node is None:
                    return None
                return {**{k: sorted(node[k]) for k in 'HTS'}, 'h': node['h'],
                        'children': [visit(path + (i,))
                                     for i in range(node['children'])]}
            return visit(root)
        if domain is not None and not domain:
            return None
        parts = {}
        for vertex, (path, part, h) in self.labels[player].items():
            if domain is not None and vertex not in domain:
                continue
            if path[:len(root)] != root:
                continue
            for depth in range(len(root), len(path) + 1):
                prefix = path[:depth]
                parts.setdefault(prefix, {'h': h + 2 * (len(path) - depth),
                                           'H': [], 'T': [], 'S': []})
            parts[path][part].append(vertex)
        if candidate:
            parts.setdefault(root, {'h': self.levels[player][root],
                                    'H': [], 'T': [], 'S': []})

        def visit(path):
            if path not in parts:
                return (dict(h=parts[path[:-1]]['h'] - 2, H=[], T=[], S=[], children=[])
                        if candidate else None)
            node = parts[path]
            indices = [p[-1] for p in sorted(parts)
                       if len(p) == len(path) + 1 and p[:-1] == path]
            if candidate:
                # Checker paths must retain gaps in the occupied host children.
                indices = range(max(indices, default=-1) + 1)
            node = {**{k: sorted(node[k]) for k in 'HTS'}, 'h': node['h'],
                    'children': [visit(path + (i,)) for i in indices]}
            return node
        return visit(root)

    def materialized(self, player):
        """Root TOP lies outside the certified dominion, but stays in replay."""
        node = self.tree(player)
        if self.labels[player] is not None and node is not None:
            node['S'] = []
            if not vertices(node, False):
                return None
        return node

    def apply(self, event):
        kind = event['event']
        if kind == 'header':
            assert event['schema'] == 'strahler-trace/1'
            if event.get('algorithm') == 'strahler':
                self.pm_floored_vertices = [0, 0]
            for option in event.get('options', ()):
                if option == '--':
                    break
                if option.startswith('--search='):
                    self.scc_probe = option == '--search=skip-chain-scc'
            return
        assert event['step'] == self.step + 1, event
        self.step = event['step']
        player = event.get('player', 0)
        path = tuple(event.get('path', ()))
        if self.pm_floored_vertices is not None:
            if kind == 'phase':
                assert event['phase'] == 'prefix_floors'
                assert event['round'] == (self.step + 1) // 2 and player == (self.step - 1) % 2
                k, t = event['round_pair']
                assert type(k) is int and k >= 1 and type(t) is int and t >= 0, event
                scheduled = event.get('scheduled_pair')
                # Legacy PM traces only have effective pairs.
                if self.step == 1:
                    self.pm_records_schedule = 'scheduled_pair' in event
                assert ('scheduled_pair' in event) == self.pm_records_schedule, event
                assert ('depth' in event) == self.pm_records_schedule, event
                if self.pm_records_schedule:
                    host_k, host_t = scheduled
                    depth = event['depth']
                    assert type(host_k) is int and type(host_t) is int, event
                    assert type(depth) is int and depth >= 0, event
                    assert (k, t) == (min(host_k, depth + 1), host_t), event
                if player == 0:
                    self.pm_even_host = k, t, scheduled
                else:
                    even_k, even_t, even_schedule = self.pm_even_host
                    assert even_k <= k <= even_k + 1 and t == even_t, event
                    assert scheduled == even_schedule, event
                count = event['floored_vertices']
                assert type(count) is int and 0 <= count <= event['active_count']
                assert event['floor_seconds'] >= 0
                self.pm_floored_vertices[player] += count
            elif kind == 'result':
                assert self.step == 2 * event['result']['rounds'] + 1
                assert type(event['result']['complete']) is bool
            else:
                assert kind == 'incomplete'
            return
        if kind == 'phase':
            if event['phase'] in ('k_raised', 't_raised'):
                self.round_parameters.append((event['phase'], event['value']))
            elif event['phase'] == 'iteration_done':
                assert not self.scc_probe or 'round_pair' in event, event
                if 'round_pair' in event:
                    k, t = event['round_pair']
                    assert list(self.round_parameters) == [('k_raised', k), ('t_raised', t)], event
                self.round_parameters.clear()
            elif event['phase'] == 'labels_reset':
                self.labels[player] = {}
                self.levels[player] = {}
            elif event['phase'] == 'discard':
                self.nodes[player] = {p: n for p, n in self.nodes[player].items()
                                      if p[:len(path)] != path}
            elif event['phase'] == 'shave_applied':
                actual = [self.materialized(p) for p in range(2)]
                assert actual == event['result']['trees'], (actual, event)
                self.shaves.append(actual)
                self.nodes = [{}, {}]
                self.labels = [None, None]
                self.levels = [{}, {}]
        elif kind == 'set':
            self.labels[player] = None
            node = self.nodes[player].setdefault(
                path, {'H': set(), 'T': set(), 'S': set()})
            node.update(h=event['h'], children=event['children'])
            node[event['part']] = set(event['vertices'])
            for child in list(self.nodes[player]):
                if (len(child) > len(path) and child[:len(path)] == path and
                        child[len(path)] >= event['children']):
                    del self.nodes[player][child]
        elif kind == 'move':
            moved = set(event['vertices'])
            self.nodes[player][path][event['part']] -= moved
            self.nodes[player][tuple(event['to_path'])][event['to_part']] |= moved
        elif kind == 'labels':
            assert self.labels[player] is not None, event
            self.labels[player][event['vertex']] = path, event['part'], event['h']
            for depth in range(len(path) + 1):
                self.levels[player][path[:depth]] = event['h'] + 2 * (len(path) - depth)
        elif kind == 'result':
            assert not (self.scc_probe and self.round_parameters), 'missing iteration_done before result'
            actual = [self.materialized(p) for p in range(2)]
            assert actual == event['result']['trees'], (actual, event['result']['trees'])
            assert self.shaves == [s['certified']['trees']
                                    for s in event['result']['shaves']]


def check_input(event, node):
    """The tiny C checker accepts a preorder tree, using external vertex IDs."""
    def ids(values):
        return f'{len(values)} ' + ' '.join(map(str, sorted(values))) + ' '

    def encode(current):
        if current is None:
            return '0 '
        output = f"1 {current['h']} " + ids(set(current['H']) | set(current['T']))
        output += f"{len(current['children'])} "
        for child in current['children']:
            output += ids(vertices(child, False)) + ids(vertices(child)) + encode(child)
        return output
    return f"{event['player']} " + ids(event['subgame']) + encode(node) + '\n'
