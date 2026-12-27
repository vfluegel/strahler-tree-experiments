"""Publication views work with or without the notebook extras."""
from copy import deepcopy
from math import hypot
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from xml.etree import ElementTree as ET

import pytest

from strahler import Game, decompose, genstree, progress_measures
from strahler.drawing import GameView, TreeView


CYCLE = '''parity 5;
0 0 0 0 "a";
1 1 0 0,2 "b";
2 3 1 2 "c";
3 2 1 2,4 "d";
4 2 0 5 "x";
5 1 1 4 "y";
'''


@pytest.fixture
def game():
    with Game.from_text(CYCLE) as g:
        yield g


def measures(game, k, shave=False):
    result = progress_measures(game, k=k, t=1, initial_shave='none', iter_shave=shave,
                               priority_mode='compact', prefix_floors=False)
    return result['rounds'][0]['trees']


def nodes(node):
    yield node
    for child in node['children']:
        yield from nodes(child)


def labels(svg):
    return [''.join(t.itertext()) for t in ET.fromstring(svg).iterfind('.//{*}text')]


def test_pm_membership_and_priorities(game):
    even, odd = measures(game, 1)
    for compact in (False, True):
        for record, name, priorities in [(even, 'a', (3, 1)), (odd, 'c', (2, 0))]:
            view = TreeView(record['tree'], game=game, compact=compact)
            text = ' '.join(labels(view.to_svg()))
            assert name in text and all(f'p={p}' in text for p in priorities)
    even, _ = measures(game, 2)
    tree = TreeView(even, game=game)
    assert [n['caption'] for n in nodes(tree.data) if not n['children']] == list('abxy')
    assert set(labels(tree.to_svg(width_mm=122))) >= {'a', 'b', 'x', 'y'}
    with Game.from_text('20 1 0 20 "A"; 5 1 0 5 "Z"; 42 1 1 42;') as other:
        leaf = dict(priority=None, children=[], vertices=[20, 42, 5])
        assert labels(TreeView(leaf, game=other, compact=True).to_svg()) == ['Z, A, 42']
        assert labels(TreeView(leaf, aggregate=True).to_svg(width_mm=122)) == ['3']


def test_local_ad_membership(game):
    ad = decompose(game, 'lifting', tree_k=1, tree_t=0, initial_shave='none',
                   iter_shave=False, priority_mode='compact')
    even, odd = ad.trees
    view = TreeView(even, mode='tree', game=game)
    assert view.data['vertices'] == [0, 1, 4, 5] and view.data['local'] == []
    assert 'ℓ=4' in ' '.join(labels(view.to_svg()))
    text = labels(view.to_svg(width_mm=122))
    assert set(text) == {'ℓ=4', 'ℓ=2', 'ℓ=0', 'H ∅  T ∅  S ∅', 'H x  T y  S ∅', 'H a  T ∅  S b'}
    single = TreeView(odd, game=game, mode='tree', compact=True)
    assert labels(single.to_svg()) == ['H c  T d  S ∅', 'ℓ=3']
    assert float(ET.fromstring(single.to_svg()).get('width')) < 200
    counts = TreeView(even, mode='tree', aggregate=True)
    assert 'H 1  T 0  S 1' in labels(counts.to_svg(width_mm=122))


@pytest.mark.parametrize('other', [dict(h=2), dict(priority=0), {}])
def test_mixed_level_labels(other):
    tree = dict(h=4, children=[dict(h=0), other])
    view = TreeView(tree, mode='tree', compact=True)
    for width in (None, 122):
        with pytest.raises(ValueError, match='level labels.*depth 1'):
            view.to_svg(width_mm=width)


def index(node, occupied=False):
    ranks = [index(c, occupied) for c in node['children'] if not occupied or c['occupied']]
    return max(ranks) + (ranks.count(max(ranks)) > 1) if ranks else 1


def test_full_host_order_and_union(game):
    host = genstree(2, 3, 1)
    bare = TreeView(host, compact=True)
    before = [n['point'] for n in nodes(bare.data)]
    assert [n['component'] for n in bare.data['children']] == ['00', '0', '01', '', '10', '1', '11']
    for record, positions, names in zip(measures(game, 2), [[1, 2, 4, 5], [1, 2]], ['abxy', 'cd']):
        view = TreeView(host, game=game, occupied=record)
        assert [n['point'] for n in nodes(view.data)] == before
        assert view.data['player'] == (0 if names == 'abxy' else 1)
        leaves = [n for n in nodes(view.data) if not n['children']]
        assert [i for i, leaf in enumerate(leaves, 1) if leaf['occupied']] == positions
        assert [n['caption'] for n in leaves if n['occupied']] == list(names)
        assert index(view.data) == index(view.data, occupied=True) == 2
        svg = ET.fromstring(view.to_svg(width_mm=122))
        assert len(svg.findall('.//{*}circle')) == len(before)
        expected = ({('00', ''): 'a', ('0', ''): 'b', ('', '00'): 'x', ('', '0'): 'y'}
                    if names == 'abxy' else {('00', ''): 'c', ('0', ''): 'd'})
        check_addresses(svg, host, expected, (3, 1) if names == 'abxy' else (2, 0))
        raw = TreeView(host, game=game, occupied=record['tree'])
        check_addresses(ET.fromstring(raw.to_svg()), host, expected, (3, 1) if names == 'abxy' else (2, 0))
        assert 'status' not in raw.data
        assert all('span' not in n for n in nodes(view.data))


def check_addresses(svg, host, expected, priorities):
    groups = {tuple(json.loads(g.get('data-path'))): g for g in svg.findall('{*}g')}
    levels = {t.text: float(t.get('y')) for t in groups[()].findall('{*}text') if t.text.startswith('p=')}
    assert set(levels) == {f'p={p}' for p in priorities}

    def visit(node, path, address):
        group = groups.pop(path)
        circle = group.find('{*}circle')
        x, y = float(circle.get('cx')), float(circle.get('cy'))
        used = any(word[:len(path)] == address for word in expected)
        assert (circle.get('fill') != 'white') == used
        if path:
            component = group.find('{*}text')
            assert component.text == (address[-1] or 'ε')
            assert float(component.get('y')) == levels[f'p={priorities[len(path)-1]}']
            caption = group.find("{*}text[@text-anchor='middle']")
            assert (caption.text if caption is not None else None) == expected.get(address)
            if caption is not None:
                assert float(caption.get('x')) == x and float(caption.get('y')) > y
        for i, (child, link) in enumerate(zip(node['children'], group.findall('{*}path'), strict=True)):
            child_x, child_y, occupied = visit(child['node'], path+(i,), address+(child['label'],))
            d = link.get('d').split()
            assert list(map(float, [d[1], d[2], d[4], d[-1]])) == [x, y, child_x, child_y]
            assert y < levels[f'p={priorities[len(path)]}'] < child_y
            assert ('stroke-dasharray' not in link.attrib) == occupied
        return x, y, used

    visit(host['tree'], (), ())
    assert not groups


def test_native_effective_host_and_original_priorities(game):
    even, _ = measures(game, 100)
    assert even['parameters']['k'] == 3
    host = genstree(3, 3, 1)
    view = TreeView(host, game=game, occupied=even)
    check_addresses(ET.fromstring(view.to_svg()), host, {('00', '0'): 'a', ('0', '00'): 'b, x',
                                                       ('0', '0'): 'y'}, (3, 1))
    with Game.from_text(CYCLE.replace('2 3 1', '2 101 1')) as g:
        players = progress_measures(g, k=2, t=1, initial_shave='none', iter_shave=False,
                                    prefix_floors=False)['rounds'][0]['trees']
        host = genstree(2, 3, 1)
        bare = TreeView(host, compact=True)
        overlays = []
        for record, priorities in zip(players, [(101, 1), (2, 0)]):
            overlay = TreeView(host, game=g, occupied=record)
            overlays.append(overlay)
            assert [n['point'] for n in nodes(overlay.data)] == [n['point'] for n in nodes(bare.data)]
            svg = ET.fromstring(overlay.to_svg(width_mm=122))
            for i, priority in enumerate(priorities, 1):
                level = next(e for e in svg.iterfind('.//{*}text') if e.text == f'p={priority}')
                edge = svg.find(f"{{*}}g[@data-path='{json.dumps([0]*i, separators=(',', ':'))}']/{{*}}text")
                assert level.get('y') == edge.get('y')
        row = ET.fromstring(bare.to_svg(*overlays, width_mm=240))
        panels = row.findall('{*}svg')
        assert len(panels) == 3
        assert len({tuple(p.get('viewBox').split()[::2]) for p in panels}) == 1
        assert len({p.get('width') for p in panels}) == 1
        assert all(float(a.get('x'))+float(a.get('width')) < float(b.get('x'))
                   for a, b in zip(panels, panels[1:]))


def test_status_only_from_supplied_sets(game):
    row = progress_measures(game, k=1, t=1, initial_shave='none', iter_shave=False,
                            prefix_floors=False)['rounds'][0]
    host = genstree(1, 3, 1)
    even = row['trees'][0]
    view = TreeView(host, occupied=dict(even, unresolved=row['unresolved']))
    assert '4 unresolved' in labels(view.to_svg())
    for aggregate, caption in [(False, '0'), (True, '1')]:
        plain = TreeView(host, occupied=even, aggregate=aggregate)
        assert set(labels(plain.to_svg())) == {'p=3', 'p=1', 'ε', caption}
        assert plain.data['extent']['compact'][1] < view.data['extent']['compact'][1]
    with pytest.raises(ValueError, match='non-finite'):
        TreeView(host, occupied=dict(even, unresolved=[0]))
    with Game.from_text('0 0 0 0;') as g:
        even, odd = progress_measures(g, k=1, t=0, initial_shave='loops')['rounds'][0]['trees']
        for player, height, status in [(even, 1, 'No finite ranks · 1 shaved'), (odd, 2, 'No finite ranks')]:
            view = TreeView(genstree(1, height, 0), occupied=player)
            assert status in labels(view.to_svg(width_mm=122))
            assert not view.data['vertices']


def test_occupied_mode_and_caption_fit(game):
    record, _ = measures(game, 2)
    host = genstree(2, 3, 1)
    with pytest.raises(ValueError, match='tree'):
        TreeView(host, occupied=record, mode='squares')
    view = TreeView(host, occupied=record)
    with pytest.raises(ValueError, match='tree'):
        view.mode = 'squares'
    game.names[0] = 'W'*50
    record['tree']['children'] = record['tree']['children'][:1]
    single = TreeView(host, occupied=record, game=game)
    check_addresses(ET.fromstring(single.to_svg(width_mm=122)), host, {('00', ''): 'W'*50}, (3, 1))
    with pytest.raises(ValueError, match='captions do not fit'):
        TreeView(host, occupied=measures(game, 2)[0], game=game).to_svg(width_mm=122)


def test_dummy_bit_and_attraction(game):
    even, _ = measures(game, 1, shave=True)
    assert even['attracted'] == [1]
    view = TreeView(genstree(1, 3, 1), occupied=even, game=game)
    assert '1 attracted' in labels(view.to_svg())
    assert view.data['vertices'] == [0]
    assert labels(view.to_svg()).count('ε') == 2
    assert 'a' in labels(view.to_svg()) and 'b' not in labels(view.to_svg())
    assert list(nodes(view.data))[-1]['rank'] == ['0', '']
    even['attracted'].append(0)
    with pytest.raises(ValueError, match='non-finite'):
        TreeView(genstree(1, 3, 1), occupied=even)


def test_invalid_occupancy(game):
    host = genstree(2, 3, 1)
    even, _ = measures(game, 2)
    for key in ('k', 't', 'depth'):
        bad = deepcopy(even)
        bad['parameters'][key] += 1
        with pytest.raises(ValueError, match='parameters'):
            TreeView(host, occupied=bad)
    for child in (None, {}, {'label': '0'}, {'node': {}}, {'node': None, 'label': '0'}):
        bad = deepcopy(even)
        bad['tree']['children'].append(child)
        with pytest.raises(ValueError, match='child'):
            TreeView(host, occupied=bad)
    broken = deepcopy(host)
    broken['tree']['children'].append(None)
    with pytest.raises(ValueError, match='host child'):
        TreeView(broken, occupied=even)
    edge = even['tree']['children'][0]
    edge['node']['component'] = '01'
    with pytest.raises(ValueError, match='component'):
        TreeView(host, occupied=even)
    del edge['node']['component']
    edge['label'] = '000'
    with pytest.raises(ValueError, match='address'):
        TreeView(host, occupied=even)
    edge['label'] = '00'
    leaf = edge['node']['children'][0]['node']
    leaf['local'] = [1]
    with pytest.raises(ValueError, match='Conflicting'):
        TreeView(host, occupied=even)
    del leaf['local']
    leaf['vertices'] = [1]
    with pytest.raises(ValueError, match='Duplicate'):
        TreeView(host, occupied=even)
    leaf['vertices'] = []
    with pytest.raises(ValueError, match='leaf'):
        TreeView(host, occupied=even)
    path, _ = measures(game, 1)
    path['tree']['children'][0]['label'] = '00'
    with pytest.raises(ValueError, match='address'):
        TreeView(genstree(1, 3, 1), occupied=path)


def test_host_structure_includes_unused_branches(game):
    even, _ = measures(game, 2)
    host = genstree(2, 3, 1)
    edges = host['tree']['children']
    for bad in (edges[:-1], edges[::-1], edges[:-1]+[dict(label='11', node=dict(tree=None))]):
        with pytest.raises(ValueError, match='host'):
            TreeView(dict(host, tree=dict(children=bad)), occupied=even)
    unused = edges[-1]['node']['children'][0]['node']
    for node in (host['tree'], unused):
        for field in ('vertices', 'local', 'H', 'T', 'S'):
            node[field] = [123]
            with pytest.raises(ValueError, match='membership'):
                TreeView(host, occupied=even)
            del node[field]


def test_fit_and_headless_export(tmp_path):
    large = TreeView(genstree(3, 4, 2))
    with pytest.raises(ValueError, match=r'at least (\d+(?:\.\d+)?) mm') as error:
        large.save(tmp_path/'large.svg', width_mm=122)
    minimum = float(re.search(r'at least ([\d.]+)', str(error.value))[1])
    assert minimum > 122 and large.to_svg(width_mm=minimum)
    with pytest.raises(ValueError, match='positive'):
        large.to_svg(width_mm=0)
    source = Path(__file__).resolve().parents[1]/'python'
    # Even where notebook extras are installed, the drawing module must leave them unloaded.
    subprocess.run([sys.executable, '-I', '-B', '-c', """
import sys
sys.path.insert(0, sys.argv[1])
from strahler.drawing import GameView, TreeView
assert not {'anywidget', 'traitlets', 'ipywidgets', 'strahler.widgets', 'cairosvg'} & sys.modules.keys()
""", source], cwd=tmp_path, check=True)
    # No inherited PYTHONPATH, user site, notebook stack, or CairoSVG.
    subprocess.run([sys.executable, '-I', '-B', '-S', '-c', """
import sys
sys.path.insert(0, sys.argv[1])
from strahler.drawing import TreeView
TreeView(dict(h=0, H=[10]), mode='tree').save('headless.svg', width_mm=122)
assert not {'anywidget', 'traitlets', 'ipywidgets', 'strahler.widgets', 'cairosvg'} & sys.modules.keys()
from strahler.widgets import TreeView
assert 'part-H' in TreeView(dict(H=[10]), mode='boxes').to_svg()
try:
    TreeView().save('x.pdf')
except ImportError as error:
    assert 'CairoSVG' in str(error)
else:
    raise AssertionError('missing CairoSVG accepted')
""", source], cwd=tmp_path, check=True)
    assert 'ℓ=0' in labels((tmp_path/'headless.svg').read_text())


def cycle_view(game):
    return GameView(game, coordinates={i: (100*i, 0) for i in range(6)})


def test_moves_end_on_polygons(game):
    view = cycle_view(game)
    svg = ET.fromstring(view.to_svg(width_mm=122))
    assert len(svg.findall('{*}g/{*}rect')) == len(svg.findall('{*}g/{*}polygon')) == 3
    curves = svg.findall('{*}path')
    heads = svg.findall('{*}polygon')
    assert len(heads) == 8
    assert len(curves) == 8
    def on_boundary(vertex, x, y):
        shape = svg.find(f"{{*}}g[@data-vertex='{vertex}']")[0]
        u, v = map(float, shape.get('transform')[10:-1].split())
        if shape.tag.endswith('rect'):
            assert max(abs(x-u), abs(y-v)) == pytest.approx(float(shape.get('width'))/2, abs=.0001)
        else:
            points = [tuple(map(float, p.split(','))) for p in shape.get('points').split()]
            assert any(abs(hypot(x-u-i, y-v-j)+hypot(x-u-k, y-v-l)-hypot(i-k, j-l)) < .0001
                       for (i, j), (k, l) in zip(points, points[1:]+points[:1]))

    for (a, b), curve, head in zip(game.edges, curves, heads, strict=True):
        path = curve.get('d').split()
        assert path[3] == 'C'
        sx, sy, _, _, cx, cy, x, y = map(float, path[1:3]+path[4:])
        on_boundary(a, sx, sy)
        on_boundary(b, x, y)
        assert tuple(map(float, head.get('points').split()[1].split(','))) == (x, y)
        u, v = view.data['vertices'][b]['xy']
        assert (u-x)*(x-cx) + (v-y)*(y-cy) > 0
        if a == b:
            assert sx < u < x and cy < y < v
        if {a, b} == {4, 5}:
            assert (sy-v)*(a-b) < 0 and (y-v)*(a-b) < 0


@pytest.mark.parametrize('owner', [0, 1])
def test_four_approaches(owner):
    from strahler.drawing import _boundary, _OWNER_STYLES
    points = [(-20, -20), (-20, 20), (20, 20), (20, -20)]
    if owner:
        points = [tuple(map(float, s.split(','))) for s in _OWNER_STYLES['1']['attrs']['points'].split()]
    for dx, dy in [(1, 0), (0, 1), (-1, 0), (0, -1)]:
        x, y = _boundary(dict(owner=owner, xy=[0, 0]), dx, dy)
        assert x*dx+y*dy > 0 and x*dy == y*dx
        assert any(abs(hypot(x-a, y-b)+hypot(x-c, y-d)-hypot(a-c, b-d)) < .00001
                   for (a, b), (c, d) in zip(points, points[1:]+points[:1]))


def test_parallel_moves_and_clearance():
    with Game.from_text('0 2 0 0,0,1,1; 1 1 1 0; 2 2 0 2;') as game:
        for x in (0, 1):
            with pytest.raises(ValueError, match='coordinates.*0.*1'):
                GameView(game, {0: (0, 0), 1: (x, 0), 2: (100, 0)})
        view = GameView(game, {0: (0, 0), 1: (50, 0), 2: (100, 0)})
        for svg in (view.to_svg(), view.to_svg(width_mm=122)):
            root = ET.fromstring(svg)
            assert len({path.get('d') for path in root.findall('{*}path')}) == len(game.edges)


def test_caption_overlap_only_prevents_print():
    with Game.from_text(''.join(f'{v} 0 0 {v} "vertex-{v}-example";' for v in range(12))) as game:
        view = GameView(game)
        assert 'vertex-0-example' in labels(view.to_svg())
        with pytest.raises(ValueError, match='vertices 0 and 1.*wider spacing or shorter names'):
            view.to_svg(width_mm=150)
        spaced = GameView(game, {v: (v % 3, v // 3) for v in game.vertices})
        assert 'vertex-0-example' in labels(spaced.to_svg(width_mm=150))


def test_dense_automatic_layers():
    with Game.from_text(''.join(f'{v} 0 0 {v};' for v in range(25))) as game:
        data = GameView(game).data
        xs = sorted(v['xy'][0] for v in data['vertices'])
        assert min(b-a for a, b in zip(xs, xs[1:])) > 42
        assert xs[-1]+22 < data['size'][0]


def test_tiny_loop_and_textless_host():
    with Game.from_text('0 0 0 0;') as game:
        for width in (1, 4):
            root = ET.fromstring(GameView(game).to_svg(width_mm=width, min_pt=.01))
            x, y, w, h = map(float, root.get('viewBox').split())
            for point in root.find('{*}polygon').get('points').split():
                u, v = map(float, point.split(','))
                assert x <= u <= x+w and y <= v <= y+h
    assert not labels(TreeView(genstree(1, 1, 0)).to_svg(width_mm=1))


def test_fit_width_is_accepted():
    view = TreeView(dict(label='W'*128), mode='tree')
    with pytest.raises(ValueError, match='at least') as error:
        view.to_svg(width_mm=1, min_pt=1.8)
    width = float(re.search(r'at least ([\d.]+)', str(error.value))[1])
    assert 'W'*128 in labels(view.to_svg(width_mm=width, min_pt=1.8))


def test_unambiguous_names_and_xml(game):
    game.names.update({0: 'same', 1: 'same', 2: '  ', 3: '<a&b>', 4: '2'})
    expected = ['same (0)', 'same (1)', '2 (2)', '<a&b>', '2 (4)', 'y']
    assert set(labels(GameView(game).to_svg())) >= set(expected)
    assert set(labels(TreeView(dict(H=list(game.vertices)), game=game).to_svg())) >= set(expected)
    record, _ = measures(game, 2)
    view = TreeView(record, game=game, compact=True)
    assert set(labels(view.to_svg())) >= {'same (0)', 'same (1)'}
    game.names[0] = 'bad\x01'
    with pytest.raises(ValueError, match=r'XML.*0001'):
        GameView(game).to_svg()


def test_font_and_legend(game, tmp_path):
    small = TreeView(dict(H=[0]), game=game, edges=False)
    assert 'Pentagon: Odd' in small.to_svg(width_mm=122)
    options = dict(width_mm=122, owner_legend=False)
    without = small.to_svg(**options)
    assert 'Pentagon: Odd' not in without
    assert float(ET.fromstring(without).get('viewBox').split()[2]) < float(
        ET.fromstring(small.to_svg(width_mm=122)).get('viewBox').split()[2])
    view = GameView(game)
    view.highlight([1], name='selected')
    view.outlines = [dict(name='violation', colour='#aaa', violations=[])]
    text = labels(view.to_svg(**options))
    assert {'selected', 'violation'} <= set(text) and not any('Pentagon:' in t for t in text)
    with pytest.raises(ValueError, match='unavailable'):
        view.to_svg(font_family='This face does not exist', **options)
    view.highlight([2], name='漢')
    with pytest.raises(ValueError, match='glyph.*6F22'):
        view.to_svg(**options)
    if 'Nimbus Roman' not in subprocess.check_output(['fc-match', 'Nimbus Roman'], text=True):
        pytest.skip('Nimbus Roman unavailable')
    options['font_family'] = 'Nimbus Roman'
    game.names.update({0: 'iiiiii', 1: 'iiiiii2'})
    overlay = TreeView(genstree(2, 3, 1), occupied=measures(game, 2)[0], game=game)
    assert 'iiiiii' in labels(overlay.to_svg(**options))
    with pytest.raises(ValueError, match='captions'):
        overlay.to_svg(width_mm=122)
    widths = []
    for char in 'iW':
        view = TreeView(dict(label=char*30), mode='tree')
        svg = view.to_svg(**options)
        view.save(tmp_path/'font.svg', **options)
        assert (tmp_path/'font.svg').read_text() == svg
        assert ET.fromstring(svg).get('font-family') == 'Nimbus Roman'
        widths.append(float(ET.fromstring(svg).get('viewBox').split()[2]))
    assert widths[1] > 2*widths[0]


def test_homebrew_cairo(monkeypatch, tmp_path):
    import ctypes
    from strahler.drawing import _font
    cairo = tmp_path/'lib/libcairo.2.dylib'
    cairo.parent.mkdir()
    cairo.touch()
    monkeypatch.setenv('HOMEBREW_PREFIX', str(tmp_path))
    monkeypatch.setattr(sys, 'platform', 'darwin')
    def load(path):
        assert path == str(cairo)
        raise OSError('test library')
    monkeypatch.setattr(ctypes, 'CDLL', load)
    with pytest.raises(OSError, match='test library'):
        _font('Noto Sans Mono, test')


def test_atomic_export(game, tmp_path, monkeypatch):
    destination = tmp_path/'old.svg'
    destination.write_text('old')
    def fail(source, target):
        assert source.parent == target.parent == tmp_path
        assert source.read_text().startswith('<svg')
        raise OSError('rename failed')
    monkeypatch.setattr(Path, 'replace', fail)
    with pytest.raises(OSError, match='rename failed'):
        GameView(game).save(destination)
    assert destination.read_text() == 'old' and list(tmp_path.iterdir()) == [destination]


def test_print_exports(game, tmp_path):
    source = (Path(__file__).parent/'games/otj22-fig1.gm').read_text()
    for i, name in enumerate('abcdefghij', 1):
        source = source.replace(f'"{name}"', f'"v{i}"')
    with Game.from_text(source) as other:
        ad = decompose(other, 'zielonka', priority_mode='compact')
        boxes = TreeView(ad.trees[0], game=other, mode='squares', edges=False)
    path, branch = [TreeView(genstree(k, 3, 1), game=game, occupied=measures(game, k)[0])
                    for k in (1, 2)]
    small = TreeView(dict(h=3, H=[2], T=[3]), game=game, edges=False)
    with Game.from_text('10 2 0 10 "a long name beyond the original canvas";') as other:
        long = GameView(other)
    for view, beside in [(cycle_view(game), ()), (boxes, ()), (small, ()), (long, ()), (path, (branch,))]:
        svg = view.to_svg(*beside, width_mm=122, min_pt=7)
        filename = tmp_path/'paper.svg'
        view.save(filename, *beside, width_mm=122)
        assert filename.read_text() == svg
        root = ET.fromstring(svg)
        assert root.get('width') == '122mm'
        scale = 122*72/25.4/float(root.get('viewBox').split()[2])
        assert all(float(e.get('font-size'))*scale >= 7 for e in root.iter() if 'font-size' in e.attrib)
        assert not root.findall('.//{*}image')
        if view is boxes:
            assert not root.findall('.//{*}path')
            assert 'v10' in labels(svg) and 'Sε22' in labels(svg)
        if view is long:
            assert 'a long name beyond the original canvas' in labels(svg)
        if view is small:
            assert any('Pentagon: Odd' in text for text in labels(svg))


@pytest.mark.parametrize('figure', ['game', 'boxes', 'hosts', 'long'])
def test_vector_pdf(game, tmp_path, figure):
    if not os.environ.get('STRAHLER_REQUIRE_PDF'):
        pytest.importorskip('cairosvg')
        if not all(map(shutil.which, ('pdftotext', 'pdftohtml', 'pdftocairo'))):
            pytest.skip('Poppler required for PDF inspection')
    if figure == 'game':
        views = [cycle_view(game)]
    elif figure == 'long':
        with Game.from_text('10 2 0 10 "a long name beyond the original canvas";') as other:
            views = [GameView(other)]
    elif figure == 'hosts':
        views = [TreeView(genstree(k, 3, 1), game=game, occupied=measures(game, k)[0])
                 for k in (1, 2)]
    else:
        with Game.from_file(Path(__file__).parent/'games/otj22-fig1.gm') as other:
            ad = decompose(other, 'zielonka', priority_mode='compact')
            views = [TreeView(ad.trees[0], game=other, edges=False)]
    pdf = tmp_path/'paper.pdf'
    view, *beside = views
    view.save(pdf, *beside, width_mm=122)
    data = pdf.read_bytes()
    view.save(pdf, *beside, width_mm=122)
    assert pdf.read_bytes() == data and data.startswith(b'%PDF')
    xml = subprocess.check_output(['pdftotext', '-bbox', pdf, '-'])
    document = ET.fromstring(xml)
    assert document.find(".//{*}meta[@name='CreationDate']").get('content') == '1970-01-01T00:00:00Z'
    page = document.find('.//{*}page')
    width, height = float(page.get('width')), float(page.get('height'))
    assert width == pytest.approx(122*72/25.4, abs=.01)
    words = page.findall('.//{*}word')
    expected = dict(game='a b c d x y', boxes='a b c d e f g h i j', hosts='a b x y p=3 p=1',
                    long='a long name beyond the original canvas')
    assert set(expected[figure].split()) <= {word.text for word in words}
    for word in words:
        assert 0 <= float(word.get('xMin')) <= float(word.get('xMax')) <= width
        assert 0 <= float(word.get('yMin')) <= float(word.get('yMax')) <= height
    xml = subprocess.check_output(['pdftohtml', '-xml', '-zoom', '3', '-stdout', pdf])
    doc = ET.fromstring(xml)
    assert not doc.findall('.//image')
    assert min(float(e.get('size'))/3 for e in doc.findall('.//fontspec')) >= 7
    if figure == 'game':
        # Poppler exposes the actual filled triangles, independent of SVG markers.
        drawing = tmp_path/'converted.svg'
        subprocess.run(['pdftocairo', '-svg', pdf, drawing], check=True)
        triangles = [p for p in ET.parse(drawing).iterfind('.//{*}path')
                     if re.match(r'^M [\d. -]+ L [\d. -]+ L [\d. -]+ Z', p.get('d'))]
        assert len(triangles) == len(game.edges)
        for triangle, curve in zip(triangles, view.data['paths']):
            a, b, x, y, c, d = map(float, re.findall(r'-?\d+(?:\.\d+)?', triangle.get('d'))[:6])
            u, v, tx, ty = map(float, curve[0].split()[-4:])
            dx, dy = x-(a+c)/2, y-(b+d)/2
            assert dx*(tx-u)+dy*(ty-v) > .99*hypot(dx, dy)*hypot(tx-u, ty-v)
