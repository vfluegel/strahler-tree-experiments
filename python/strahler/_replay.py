"""Replay borrowed-set and label events without using result trees as state."""

from collections import deque

if __package__:
    from . import _tree_json
    from .gen_host_order import lexicographic_order, ratio_order, table_schedule
else:  # Standalone CLI trace tests.
    import _tree_json
    from gen_host_order import lexicographic_order, ratio_order, table_schedule


def _trace_options(header):
    """Resolve recorded CLI options, including defaults selected by the producing version."""
    options = {}
    for arg in header.get('options', ()):
        if arg == '--':
            break
        key, equals, value = arg.partition('=')
        if key in ('--compress', '--iter-shave', '--no-iter-shave', '--prefix-floors', '--no-prefix-floors'):
            assert not equals, arg
            options[key.replace('--no-', '--')] = not key.startswith('--no-')
        elif key.startswith('--'):
            options[key] = value

    algorithm = header.get('algorithm')
    search = options.get('--search')
    recorded_search = header.get('default_search')
    assert options.get('--algorithm', algorithm) == algorithm, header
    format_ = options.get('--format', 'dot')
    assert format_ != 'stats' or '--no-verify' not in options, header
    pm = algorithm == 'strahler'
    allowed = {'--algorithm', '--format', '--player', '--labels', '--max-set-items',
               '--priority-mode', '--stats', '--trace', '--compress', '--no-verify'}
    allowed.update({'--prefix-floors'} if pm else {'--view', '--max-host-leaves', '--trace-limit'})
    if 'default_search' in header:
        # Only flags independent of the host, search and shaving choices can accompany a default.
        assert algorithm in ('strahler', 'lifting', 'lifting-sym') and recorded_search, header
    else:
        allowed.update({'--search', '--start-k', '--start-t', '--iter-shave', '--initial-shave'})
        allowed.update({'--k', '--t', '--repeat-fixed'} if pm else
                       {'--adaptive-t', '--tree-k', '--tree-t', '--tree-file', '--kary'})
    assert options.keys() <= allowed, header
    mode = options.get('--search', recorded_search)
    assert mode in (None, 'ratio', 'lexicographic', 'table', 'monotone-tab', 'skip-chain',
                    'skip-chain-tab') or (mode == 'skip-chain-scc' and algorithm == 'lifting'), header
    iterative = options.get('--iter-shave', False)
    starts = {'--start-k', '--start-t'} & options.keys()
    if search in ('skip-chain', 'skip-chain-tab', 'skip-chain-scc'):
        assert iterative and not starts, header
    if pm:
        fixed = '--k' in options
        assert fixed == ('--t' in options) and not (fixed and search), header
        assert '--repeat-fixed' not in options or (fixed and iterative), header
        assert not starts or search == 'lexicographic', header
        assert options.get('--prefix-floors', recorded_search is not None), header
        assert format_ in ('dot', 'json', 'leaves', 'stats'), header
    else:
        assert algorithm in ('lifting', 'lifting-sym', 'zielonka', 'zielonka-sym'), header
        adaptive = '--adaptive-t' in options or search is not None
        strahler_host = adaptive or '--tree-k' in options
        assert sum((strahler_host, '--tree-file' in options, '--kary' in options)) <= 1, header
        assert '--tree-t' not in options or ('--tree-k' in options and not adaptive), header
        assert '--adaptive-t' not in options or (search is None and algorithm == 'lifting'), header
        assert not starts or search == 'lexicographic' or (
            starts == {'--start-t'} and '--adaptive-t' in options), header
        if algorithm.startswith('zielonka'):
            assert not (strahler_host or iterative or
                        {'--tree-file', '--kary', '--max-host-leaves'} & options.keys()), header
        assert format_ in ('dot', 'json', 'winners', 'stats'), header
        if format_ in ('json', 'winners'):
            assert not {'--view', '--labels', '--max-set-items'} & options.keys(), header
        if format_ == 'winners':
            assert algorithm == 'zielonka' and '--no-verify' not in options, header
            assert options.get('--player', 'both') == 'both', header

    if recorded_search is not None:
        options['--search'] = recorded_search
        options['--iter-shave'] = True
        if pm:
            options.setdefault('--prefix-floors', True)
    return options


def _pm_initial_pair(options, vertices):
    if '--k' in options:
        return int(options['--k']), int(options['--t'])
    if options.get('--search') in (None, 'ratio'):
        return (1, 1)
    t_max = max(0, vertices.bit_length() - 1)
    return int(options.get('--start-k', 1)), min(int(options.get('--start-t', 0)), t_max)


def _pm_schedule(options, vertices, height, first):
    """Host trials in pm_solve order, before repeats on productive shaves."""
    search = options.get('--search')
    iterative = options.get('--iter-shave', False)
    if '--k' in options:
        return [first]
    t_max = max(0, vertices.bit_length() - 1)
    if search is None:
        return ratio_order(min(height - int(iterative), t_max + 2), t_max)
    k_max = min(height, t_max + 1)
    if search == 'ratio':
        return ratio_order(k_max, t_max) if t_max or vertices == 0 else []
    if search in ('table', 'monotone-tab', 'skip-chain-tab'):
        return table_schedule(search, height, k_max, t_max)
    assert search in ('lexicographic', 'skip-chain'), options
    return [p for p in lexicographic_order(k_max, t_max, t_max)
            if p >= first and (search != 'skip-chain' or p == (1, 0) or p >= (2, 1))]


def vertices(node, side=True):
    result = set()
    stack = [node]
    while stack:
        current = stack.pop()
        if current is not None:
            result.update(current['H'], current['T'])
            if side or current is not node:
                result.update(current['S'])
            stack.extend(current['children'])
    return result


def _certificates(trees):
    # Canonical strings compare deeply nested trees and keep replay checkpoints immutable.
    return tuple(_tree_json.dumps(tree, sort_keys=True) for tree in trees)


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
            roots = []
            stack = [(root, roots)]
            while stack:
                path, siblings = stack.pop()
                node = self.nodes[player].get(path)
                if node is None:
                    siblings.append(None)
                    continue
                children = []
                siblings.append(dict(h=node['h'], **{k: sorted(node[k]) for k in 'HTS'}, children=children))
                stack.extend((path + (i,), children) for i in reversed(range(node['children'])))
            return roots[0]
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

        for path in sorted(parts):
            node = parts[path]
            for k in 'HTS':
                node[k].sort()
            node['children'] = []
            if path != root:
                parent = parts[path[:-1]]
                children = parent['children']
                # Checker paths must retain gaps in the occupied host children.
                if candidate:
                    children.extend(dict(h=parent['h'] - 2, H=[], T=[], S=[], children=[])
                                    for _ in range(len(children), path[-1]))
                children.append(node)
        return parts.get(root)

    def materialized(self, player):
        """Root TOP lies outside the certified dominion, but stays in replay."""
        node = self.tree(player)
        if self.labels[player] is not None and node is not None:
            node['S'] = []
            if not vertices(node, False):
                return None
        return node

    def _pm_phase(self, event, player):
        assert event['phase'] == 'prefix_floors'
        assert event['round'] == self.pm_phases // 2 + 1 and player == self.pm_phases % 2
        assert 'depth' in event and 'scheduled_pair' in event, 'PM schedule replay requires player depths'
        depth, active = event['depth'], event['active_count']
        assert type(depth) is int and depth >= 0 and type(active) is int and active >= 0, event
        host_k, host_t = event['scheduled_pair']
        k, t = event['round_pair']
        assert all(type(n) is int for n in (k, t, host_k, host_t)), event
        assert (k, t) == (min(host_k, depth + 1), host_t) and k >= 1 and t >= 0, event
        assert 'non_top' in event and 'attracted' in event, 'PM replay requires resolved vertex IDs'
        if self.step == 1:
            assert 'initial_active' in event, 'PM replay requires initial active vertex IDs'
            self.pm_initial = set(event['initial_active'])
            self.pm_remaining = self.pm_initial.copy()
        elif player == 0 and not self.pm_iterative:
            self.pm_remaining = self.pm_initial.copy()
        assert active == len(self.pm_remaining if self.pm_iterative else self.pm_initial), event
        if self.step <= 2:
            self.pm_depths.append(depth)
        else:
            assert depth == self.pm_depths[player], event

        if self.step == 1:
            self.pm_pair = _pm_initial_pair(self.pm_options, active)
        elif self.step == 2:
            assert depth >= 1 and depth - self.pm_depths[0] in (0, 1), event
            self.pm_order = iter(_pm_schedule(self.pm_options, self.pm_before, depth + 1, self.pm_pair))
            self.pm_pair = next(self.pm_order, None)
        if player == 0:
            self.pm_before = active
        assert (host_k, host_t) == self.pm_pair, event
        count = event['floored_vertices']
        assert type(count) is int and 0 <= count <= active
        assert event['floor_seconds'] >= 0
        self.pm_floored_vertices[player] += count
        non_top, attracted = set(event['non_top']), set(event['attracted'])
        assert not attracted or (self.pm_iterative and non_top), event
        assert non_top.isdisjoint(attracted) and (non_top | attracted) <= self.pm_remaining, event
        self.pm_remaining.difference_update(non_top, attracted)
        if player == 1:
            if not self.pm_remaining:
                self.pm_pair = None
            elif not self.pm_repeat or len(self.pm_remaining) == self.pm_before:
                self.pm_pair = next(self.pm_order, None)

    def apply(self, event):
        kind = event['event']
        if kind == 'header':
            assert event['schema'] == 'strahler-trace/1'
            options = _trace_options(event)
            self.scc_probe = options.get('--search') == 'skip-chain-scc'
            if event.get('algorithm') == 'strahler':
                self.pm_floored_vertices = [0, 0]
                self.pm_options = options
                self.pm_depths = []
                self.pm_phases = 0
                self.pm_iterative = options.get('--iter-shave', False)
                self.pm_repeat = self.pm_iterative and (
                    '--search' in options or '--repeat-fixed' in options)
            return
        assert event['step'] == self.step + 1, event
        self.step = event['step']
        player = event.get('player', 0)
        path = tuple(event.get('path', ()))
        if self.pm_floored_vertices is not None:
            assert self.step == self.pm_phases + 1, event
            if kind == 'phase':
                self._pm_phase(event, player)
                self.pm_phases += 1
            elif kind == 'result':
                rounds = event['result']['rounds']
                assert type(rounds) is int and 2 * rounds == self.pm_phases > 0, event
                assert self.pm_pair is None, 'PM search has another round'
                assert event['result']['complete'] is (not self.pm_remaining), event
                if self.pm_remaining:
                    assert '--k' in self.pm_options or (
                        self.pm_iterative and '--search' not in self.pm_options), event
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
                actual = _certificates(self.materialized(p) for p in range(2))
                assert actual == _certificates(event['result']['trees']), event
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
            actual = _certificates(self.materialized(p) for p in range(2))
            assert actual == _certificates(event['result']['trees']), event
            assert self.shaves == [_certificates(s['certified']['trees'])
                                    for s in event['result']['shaves']]


def check_input(event, node):
    """The tiny C checker accepts a preorder tree, using external vertex IDs."""
    def ids(values):
        return f'{len(values)} ' + ' '.join(map(str, sorted(values))) + ' '

    pieces = [f"{event['player']} ", ids(event['subgame'])]
    stack = [(node, False)]
    while stack:
        current, child = stack.pop()
        if child:
            pieces.extend((ids(vertices(current, False)), ids(vertices(current))))
        if current is None:
            pieces.append('0 ')
            continue
        pieces.extend((f"1 {current['h']} ", ids(set(current['H']) | set(current['T'])),
                       f"{len(current['children'])} "))
        stack.extend((child, True) for child in reversed(current['children']))
    return ''.join(pieces) + '\n'
