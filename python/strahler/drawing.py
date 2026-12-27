"""Layout and SVG output shared by the live views and offline exports."""

from collections import Counter
from functools import lru_cache
from itertools import combinations
import json
from math import ceil, cos, hypot, isfinite, pi, sin, sqrt
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from unicodedata import east_asian_width
import warnings
from xml.etree import ElementTree as ET

from . import Node, _tree_json, genstree

__all__ = ['GameView', 'TreeView']


# A regular, point-up pentagon with the same 40-pixel height as the square.
_PENTAGON_RADIUS = 40 / (1 + cos(pi / 5))
_PENTAGON = [(_PENTAGON_RADIUS*sin(2*pi*i/5), _PENTAGON_RADIUS*(1-cos(2*pi*i/5))-20)
             for i in range(5)]
_OWNER_STYLES = {
    '0': dict(player='Even', shape='rect', label='square',
              attrs=dict(x=-20, y=-20, width=40, height=40)),
    '1': dict(player='Odd', shape='polygon', label='pentagon', attrs=dict(points=' '.join(
        f'{x:.6f},{y:.6f}' for x, y in _PENTAGON))),
}
_PART_COLOURS = dict(H='#dbeafe', T='#dcfce7', S='#ffedd5')
_EDGE_LIMIT = 200
_LEGEND = 'Square: Even · Pentagon: Odd'
_FONT = 'Noto Sans Mono, monospace'
_VIOLATION_COLOURS = ('#2563eb', '#b45309')


def _ascii(text):
    return text.encode('ascii', 'xmlcharrefreplace').decode('ascii')


def _violation_title(layer, violation):
    return f"{layer['name']}: {violation['condition']} at node {json.dumps(violation['path'], separators=(',', ':'))}"


def _violations(view, field, value):
    return [(layer, v) for layer in view.outlines for v in layer['violations'] if v[field] == value]


def _svg(parent, tag, attrs=None, text=None):
    element = ET.SubElement(parent, tag, {k: str(v) for k, v in (attrs or {}).items()})
    if text is not None:
        element.text = str(text)
    return element


def _svg_root(width, height, label):
    return ET.Element('svg', xmlns='http://www.w3.org/2000/svg',
                      viewBox=f'0 0 {width} {height}', width=str(width), height=str(height),
                      role='img', attrib={'aria-label': label, 'fill': '#182538',
                      'style': 'max-width:100%;height:auto;background:white;font:12px system-ui,sans-serif'})


def _serialize_svg(svg):
    # ElementTree's writer recurses into nested square groups.
    pieces = []
    stack = [svg]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            pieces.append(item)
        elif item.tag in ('svg', 'g') and len(item):
            closing = f'</{item.tag}>'
            empty = ET.Element(item.tag, item.attrib)
            pieces.append(ET.tostring(empty, encoding='unicode', short_empty_elements=False).removesuffix(closing))
            stack.append(closing)
            stack.extend(reversed(item))
        else:
            pieces.append(ET.tostring(item, encoding='unicode'))
    return _xml_text(''.join(pieces))


def _xml_text(result):
    invalid = re.search(r'[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]', result)
    if invalid:
        raise ValueError(f'Invalid XML character U+{ord(invalid[0]):04X}')
    return result


def _svg_colour(colour):
    # SVG paint URLs could fetch external content; accept only plain colours.
    return colour if isinstance(colour, str) and re.fullmatch(
        r'#[\da-fA-F]{3,8}|[a-zA-Z]+|(?:rgb|hsl)a?\([\d.% ,+-]+\)', colour) else '#fff'


def _display_names(game):
    names = {v: ' '.join(_xml_text(game.names.get(v) or '').split()) or str(v) for v in game.vertices}
    while len(counts := Counter(names.values())) < len(names):
        names = {v: f'{name} ({v})' if counts[name] > 1 else name for v, name in names.items()}
    return names


def _occupy(params, nodes, record):
    """Match prefixes by incoming component, never by position in the pruned tree."""
    k, height, t = (params[key] for key in ('k', 'h', 't'))
    if not isinstance(record, dict):
        raise ValueError('Expected a PM player record or prefix tree')
    pm = record.get('parameters')
    if pm is not None and (pm.get('k'), pm.get('depth'), pm.get('t')) != (k, height-1, t):
        raise ValueError(f'Incompatible PM parameters {pm} for host {params}')
    for n in nodes:
        n['occupied'] = False
    excluded = set()
    counts = []
    for key in ('shaved', 'attracted', 'unresolved'):
        if record.get(key) is not None:
            excluded.update(record[key])
            if count := len(record[key]):
                counts.append(f'{count} {key}')
    rank = record.get('tree', record)
    if rank is None:
        nodes[0]['status'] = ' · '.join(['No finite ranks', *counts])
        return
    if not isinstance(rank, dict):
        raise ValueError('Missing PM root')
    nodes[0]['player'] = record.get('player', rank.get('player'))
    seen = set()
    levels = {}
    pending = [(nodes[0], rank, ())]
    while pending:
        n, rank, word = pending.pop()
        if n['occupied']:
            raise ValueError(f'Duplicate PM address {word}')
        n['occupied'] = True
        depth = len(word)
        priority = rank.get('priority')
        if priority is not None and not isinstance(priority, int):
            raise ValueError(f'Invalid PM priority at {word}')
        if priority != levels.setdefault(depth, priority):
            raise ValueError(f'Inconsistent priorities at PM level {depth}')
        local = rank.get('vertices') or []
        if not isinstance(local, list) or not all(isinstance(v, int) for v in local):
            raise ValueError(f'Invalid PM vertices at {word}')
        if rank.get('local', local) != local:
            raise ValueError(f'Conflicting PM vertices at {word}')
        edges = rank.get('children', [])
        if not isinstance(edges, list):
            raise ValueError(f'Missing PM children at {word}')
        if not edges:
            if n['children'] or not local or priority is not None:
                raise ValueError(f'Missing PM leaf or vertices at {word}')
            for v in local:
                if v in seen or v in excluded:
                    raise ValueError(f'Duplicate or non-finite PM vertex {v} at {word}')
                seen.add(v)
            n['local'] = sorted(local)
            n['vertices'].update(local)
            n['rank'] = list(word)
            continue
        if local:
            raise ValueError(f'Vertices at non-leaf PM address {word}')
        children = {c['component']: c for c in n['children']}
        for edge in edges:
            if (not isinstance(edge, dict) or not isinstance(edge.get('node'), dict)
                    or not isinstance(edge.get('label'), str)):
                raise ValueError(f'Missing PM child or edge label below {word}')
            label, child = edge['label'], edge['node']
            if (edge.get('component', label) != label or child.get('component', label) != label
                    or child.get('label', label) != label):
                raise ValueError(f'Conflicting PM component at {word + (label,)}')
            # The chain PM stores its dummy t bits only on the first edge.
            key = '' if k == 1 and not word and label == '0'*t else label
            if key not in children:
                raise ValueError(f'Impossible PM address {word + (label,)} in host {params}')
            pending.append((children[key], child, word + (label,)))
    for n in nodes:
        n['priority'] = levels.get(len(n['path']))
    if counts:
        nodes[0]['status'] = ' · '.join(counts)


@lru_cache(maxsize=16)
def _font(family):
    """Measure the regular face used by CairoSVG, including ink overhangs."""
    import ctypes as C
    from ctypes.util import find_library
    import os
    import subprocess
    import sys

    name = family.split(',')[0].strip()
    try:
        match = subprocess.check_output(
            ['fc-match', '-f', '%{family}\n%{charset}', '--', name], text=True)
    except OSError as error:
        raise ImportError('Print layout needs Fontconfig (fc-match)') from error
    faces, _, charset = match.partition('\n')
    if not name or name.casefold() not in faces.casefold().split(','):
        raise ValueError(f'Font family {name!r} is unavailable')
    coverage = set()
    for block in charset.split():
        limits = block.split('-')
        coverage.update(range(int(limits[0], 16), int(limits[-1], 16)+1))

    # Protected macOS shells can strip DYLD_* before Python starts.
    brew = Path(os.environ.get('HOMEBREW_PREFIX', '/opt/homebrew')) / 'lib/libcairo.2.dylib'
    library = str(brew) if sys.platform == 'darwin' and brew.is_file() else find_library('cairo')
    if not library:
        raise ImportError('Print layout needs the Cairo system library')
    cairo = C.CDLL(library)
    for create in (cairo.cairo_recording_surface_create, cairo.cairo_create, cairo.cairo_font_options_create):
        create.restype = C.c_void_p

    @lru_cache(maxsize=2048)
    def measure(text, size=14):
        for char in _xml_text(text):
            if ord(char) not in coverage:
                raise ValueError(f'{name} has no glyph for U+{ord(char):04X} ({char!r})')
        surface = C.c_void_p(cairo.cairo_recording_surface_create(0x3000, None))  # COLOR_ALPHA
        ctx = C.c_void_p(cairo.cairo_create(surface))
        cairo.cairo_surface_destroy(surface)
        try:
            cairo.cairo_select_font_face(ctx, name.encode(), 0, 0)
            options = C.c_void_p(cairo.cairo_font_options_create())
            cairo.cairo_font_options_set_hint_metrics(options, 1)  # CAIRO_HINT_METRICS_OFF
            cairo.cairo_set_font_options(ctx, options)
            cairo.cairo_font_options_destroy(options)
            cairo.cairo_set_font_size(ctx, C.c_double(size))
            ink, font = (C.c_double * 6)(), (C.c_double * 5)()
            cairo.cairo_text_extents(ctx, text.encode(), ink)
            cairo.cairo_font_extents(ctx, font)
            if cairo.cairo_status(ctx):
                raise ValueError(f'Cannot measure {text!r} in {name}')
            x, y, w, h, advance, _ = ink
            # Browsers anchor on the advance, CairoSVG on the ink.
            return advance + 2*max(0, -x, x+w-advance), max(font[0], -y), max(font[1], y+h)
        finally:
            cairo.cairo_destroy(ctx)
    return measure


def _notebook_width(label):
    return ceil(sum(2 if c == '∅' or east_asian_width(c) in 'WF' else 1 for c in label) * 8.54)


def _text_box(attrs, text, measure, size):
    width, up, down = measure(text, size)
    x, y = float(attrs['x']), float(attrs['y'])
    x -= {'middle': .5, 'end': 1}.get(attrs.get('text-anchor'), 0)*width
    return x, y-up, x+width, y+down


def _extrema(a, b, c, d):
    """Endpoints and interior stationary points of a cubic Bézier coordinate."""
    yield a
    yield d
    u, v, w = d-3*c+3*b-a, c-2*b+a, b-a
    if u:
        disc = v*v-u*w
        if disc < 0:
            return
        roots = ((-v-sqrt(disc))/u, (-v+sqrt(disc))/u)
    else:
        roots = [-w/(2*v)] if v else []
    for t in roots:
        if 0 < t < 1:
            yield a+t*(3*w+t*(3*v+t*u))


def _bounds(marks, measure=None, size=14, *, preview=False):
    """Bound the marks emitted by the two views, in panel coordinates."""
    boxes = []
    for tag, attrs, text in marks:
        if tag == 'text':
            boxes.append(_text_box(attrs, text, measure, size))
            continue
        if tag in ('svg', 'g', 'title', 'tspan'):
            continue
        r = float(attrs.get('stroke-width', 1))/2 if 'stroke' in attrs else 0
        if tag == 'circle':
            x, y = float(attrs['cx']), float(attrs['cy'])
            # Only previews have invisible keyboard and pointer targets.
            r = 10 if preview else r+float(attrs['r'])
            xs, ys = [x], [y]
        elif tag == 'rect':
            x, y = float(attrs['x']), float(attrs['y'])
            xs, ys = [x, x+float(attrs['width'])], [y, y+float(attrs['height'])]
        elif tag == 'polygon':
            xs, ys = zip(*(map(float, p.split(',')) for p in attrs['points'].split()))
        elif tag == 'path':
            if ' C ' not in attrs['d']:
                # Compact links lie between their endpoint circles.
                continue
            values = list(map(float, attrs['d'].replace('M', '').replace('C', '').split()))
            xs, ys = list(_extrema(*values[::2])), list(_extrema(*values[1::2]))
        else:
            raise ValueError(f'Unknown drawing mark {tag}')
        if 'transform' in attrs:
            x, y, *scale = map(float, re.findall(r'[-.\d]+', attrs['transform']))
            factor = scale[0] if scale else 1
            r *= factor
            xs, ys = [x+u*factor for u in xs], [y+v*factor for v in ys]
        boxes.append((min(xs)-r, min(ys)-r, max(xs)+r, max(ys)+r))
    left, top, right, bottom = zip(*(boxes or [(0, 0, 0, 0)]))
    pad = 2 if preview else 4
    x, y = min(left)-pad, min(top)-pad
    return [x, y, max(right)+pad-x, max(bottom)+pad-y]


def _content_box(svg, measure, size):
    return _bounds(((m.tag, m.attrib, ''.join(m.itertext()) if m.tag == 'text' else None)
                    for m in svg.iter()), measure, size)


def _compact_layout(nodes, measure):
    """Host geometry depends only on the ordered tree and its edge labels."""
    root = nodes[0]
    levels = {}
    step = 42 if any(n['component'] is not None for n in nodes) else 60
    for n in reversed(nodes):
        level = len(n['path'])
        y = level*step
        label = None
        if n['h'] is not None:
            label = (y+21, f"ℓ={n['h']}")
        elif n['priority'] is not None:
            label = (y+step-10, f"p={n['priority']}")
        if levels.setdefault(level, label) != label:
            raise ValueError(f'Inconsistent level labels at depth {level}')
        span = 39
        if n['component'] is not None:
            span = max(span, measure(n['component'] or 'ε')[0]+16)
        if 'occupied' not in n:
            span = max(span, measure(n['caption'])[0]+12)
        n['span'] = max(span, sum(c['span'] for c in n['children']))
    root['left'] = 0
    end = float('-inf')
    for n in nodes:
        x = n.pop('left') + n.pop('span')/2
        y = len(n['path'])*step
        n['point'] = [x, y]
        left = x - sum(c['span'] for c in n['children'])/2
        for child in n['children']:
            child['left'] = left
            left += child['span']
        if 'occupied' in n and n['caption']:
            half = measure(n['caption'])[0]/2
            if x-half < end+6:
                raise ValueError('Occupied captions do not fit their leaves. Use aggregate=True or shorter names.')
            end = x+half
    column = min(n['point'][0] - (0 if 'occupied' in n else measure(n['caption'])[0]/2)
                 for n in nodes)
    root['levels'] = [[column-12, *label] for label in sorted(v for v in levels.values() if v)]
    if 'status' in root:
        root['status_y'] = max(n['point'][1] for n in nodes) + (41 if root['occupied'] else 23)
    for n in nodes:
        n['marks'] = list(_compact_marks(n))


def _compact_marks(n):
    x, y = n['point']
    for child in n['children']:
        u, v = child['point']
        start = y+27 if n['caption'] else y
        path = f'M {x} {start} L {u} {v-24} V {v}' if child['component'] is not None else f'M {x} {start} L {u} {v}'
        used = child.get('occupied')
        attrs = dict(d=path, fill='none', stroke='#242b33' if used else '#777f88',
                     **{'stroke-width': 2 if used else 1.25})
        if used is False:
            attrs['stroke-dasharray'] = '4 3'
        yield 'path', attrs, None
    if n['component'] is not None:
        yield 'text', dict(x=x+6, y=y-10), n['component'] or 'ε'
    if n['caption']:
        yield 'text', {'x': x, 'y': y+21, 'text-anchor': 'middle'}, n['caption']
    if 'status' in n:
        yield 'text', {'x': x, 'y': n['status_y'], 'text-anchor': 'middle'}, n['status']
    for u, v, label in n.get('levels', ()):
        yield 'text', {'x': u, 'y': v, 'text-anchor': 'end'}, label
    used = n.get('occupied')
    ink = '#182538' if used is not False else '#777f88'
    yield 'circle', dict(cx=x, cy=y, r=4 if used else 3.5, stroke=ink,
                         fill=ink if used or (used is None and n['children']) else 'white',
                         **{'stroke-width': 1.5}), None


def _tree_layout(tree, game=None, aggregate=False, compact=False, occupied=None):
    """Shared geometry for the live JS renderer and the static SVG fallback."""
    tree = _unpack_data(tree)
    params = tree.get('parameters', {}) if isinstance(tree, dict) else {}
    host = None
    if isinstance(params, dict) and {'k', 'h', 't'} <= params.keys():
        host = (params['k'], params['h'], params['t'])
    if occupied is not None:
        if not host:
            raise ValueError('occupied requires a genstree host with k, h and t')
        if tree.get('tree') != genstree(*host)['tree']:
            raise ValueError(f'Expected genstree host children and labels for {params} without membership fields')
        tree = tree['tree']
    nodes = _layout_nodes(tree)
    if occupied is not None:
        _occupy(params, nodes, _unpack_data(occupied))
    if not nodes:
        return None
    root = nodes[0]
    if host:
        root['host'] = host
    depth = max(len(n['path']) for n in nodes)
    root['compact'] = compact or occupied is not None
    if isinstance(tree, dict):
        root['player'] = tree.get('player', root['player'])
    if root['player'] is None and root['priority'] is not None:
        root['player'] = 1 - root['priority'] % 2
    names = _display_names(game) if game else {}

    def name(v):
        return names.get(v) or str(v)

    def members(ids):
        if aggregate:
            return str(len(ids))
        return ', '.join(map(name, ids)) or '∅'

    cursor = 65
    for n in nodes:
        if n['priority'] is not None:
            n['label'] += f" (p={n['priority']})"
        if n['decomposition']:
            n['caption'] = '  '.join(f'{p} {members(n[p])}' for p in 'HTS')
        elif n['local']:
            n['caption'] = members(n['local'])
            if not n['children'] and n['measure']:
                n['label'] += ' · ' + n['caption']
        elif n['component'] is None and n['priority'] is None and n['label'] != n['name']:
            n['caption'] = n['label']
        else:
            n['caption'] = ''
        if not root['compact'] and not n['children']:
            # Full notebook boxes may now contain more than one vertex name.
            if n['measure'] and n['local']:
                n['box_width'] = max(116, _notebook_width(n['label'])+12)
            half = (n.get('box_width', 116)+1)//2+7
            n['xy'] = [cursor+half, 35 + len(n['path']) * 85]
            cursor += 2*half

    for n in reversed(nodes):
        children = n['children']
        if not root['compact'] and children:
            x = sum(c['xy'][0] for c in children) / len(children)
            n['xy'] = [x, 35 + len(n['path']) * 85]
        for child in children:
            n['vertices'].update(child['vertices'])
        n['vertices'] = sorted(n['vertices'])
        if aggregate:
            n['counts'] = {p: len(n[p]) for p in 'HTS'}

    if root['player'] in (0, 1):
        player = ('Even', 'Odd')[root['player']]
        root['description'] = player + (' decomposition' if root['decomposition'] else ' progress measure')
    root['default_mode'] = ('squares' if root['decomposition'] and
                            len(root['vertices']) <= 40 and depth <= 4 else 'tree')
    root['extent'] = dict(tree=[max(300, cursor+65), 100 + depth*85])
    if occupied is None:
        _squares(nodes, game, name, _notebook_width)
    return root


def _squares(nodes, game, name, width_of):
    root = nodes[0]
    aggregate = 'counts' in root

    def region_size(n, part):
        count = len(n[part])
        if aggregate:
            return max(28+7*(len(str(count))+len(n['name'])), width_of(f"{part} {count}"+n['name'])+10), 24
        columns = max(1, ceil(sqrt(count)))
        cell = max([64] + [width_of(name(v))+10 for v in n[part]])
        return max(48, width_of(n['name'])+20, columns*cell if count else 0), 24 + ceil(count / columns)*64

    for n in reversed(nodes):
        children = n['children']
        sizes = [c['box'][2:] for c in children]
        n['regions'] = {p: [0, 0, *region_size(n, p)] for p in 'HTS'}
        hw, hh = n['regions']['H'][2:]
        tw, th = n['regions']['T'][2:]
        sw, sh = n['regions']['S'][2:]
        width = max(hw, tw, sum(w for w, h in sizes)) + sw
        height = max(hh + th + max((h for w, h in sizes), default=0), sh)
        n['box'] = [0, 0, width, height]
    width, height = root['box'][2:]
    root['box'] = [5, 5, width, height]
    vertices = []
    for n in nodes:
        x, y, w, h = n['box']
        sw = n['regions']['S'][2]
        left = w - sw
        hh, th = (n['regions'][p][3] for p in 'HT')
        if not n['children']:
            th = h - hh
        n['regions'] = dict(H=[x, y, left, hh], T=[x, y+hh, left, th],
                            S=[x+left, y, sw, h])
        for part in (() if aggregate else 'HTS'):
            rx, ry, rw, rh = n['regions'][part]
            columns = max(1, ceil(sqrt(len(n[part]))))
            for i, v in enumerate(n[part]):
                vertices.append(dict(id=v, name=name(v),
                    owner=game.owner.get(v) if game else None,
                    priority=game.priority.get(v) if game else None,
                    path=n['path'], part=part,
                    xy=[rx + (i % columns + .5) * rw / columns, ry + 50 + (i // columns) * 64]))
        child_x = x
        for i, child in enumerate(n['children']):
            cw = child['box'][2] if i < len(n['children']) - 1 else x + left - child_x
            child['box'] = [child_x, y+hh+th, cw, h-hh-th]
            child_x += cw

    ids = {v['id'] for v in vertices}
    root['game'] = dict(vertices=vertices, edges=[list(edge) for edge in game.edges
                        if set(edge) <= ids] if game else [])
    root['colours'] = _PART_COLOURS
    legend_width = 0 if aggregate else _notebook_width(_LEGEND)+16
    root['extent']['squares'] = [max(width+10, legend_width), height + (10 if aggregate else 34)]
    if len(root['game']['edges']) <= _EDGE_LIMIT:
        _layout_edges(root['game'])
        if width_of is _notebook_width:
            _preview_graph(root['game'], *root['extent']['squares'], legend=24)


def _vertex_attrs(view, vertex):
    fill = '#fff'
    for layer in view.highlights:
        if vertex in layer['vertices']:
            fill = layer['colour']
    hot = vertex in view.hovered
    selected = view.kind == 'game' and view.selected == vertex
    return dict(fill=_svg_colour(fill), stroke='#c026d3' if hot else '#dc2626' if selected else '#182538',
                **{'stroke-width': 4 if hot or selected else 1.5})


def _svg_vertex(svg, vertex, view, printing):
    x, y = vertex['xy']
    group = _svg(svg, 'g', {'data-vertex': vertex['id']})
    style = _OWNER_STYLES.get(str(vertex['owner']))
    name = vertex['name'] or str(vertex['id'])
    if style:
        _svg(group, style['shape'], dict(style['attrs'], transform=f'translate({x} {y})',
                                        **_vertex_attrs(view, vertex['id'])))
        for i, (layer, violation) in enumerate(_violations(view, 'vertex', vertex['id'])):
            ring = _svg(group, style['shape'], dict(style['attrs'],
                        transform=f'translate({x} {y}) scale({1.18+i*.15})', fill='none',
                        stroke=layer['colour'], **{'stroke-width': 3}))
            _svg(ring, 'title', text=_violation_title(layer, violation))
        _svg(group, 'text', {'x': x, 'y': y+(5 if printing else 4), 'text-anchor': 'middle'}, vertex['priority'])
        offset = 36 if view.kind == 'game' else 34
        caption = _svg(group, 'text', {'x': x, 'y': y+(offset if printing else 31), 'text-anchor': 'middle'}, name)
        description = f"{name}: priority {vertex['priority']}, {style['player']} ({style['label']})"
    else:
        caption = _svg(group, 'text', {'x': x, 'y': y+4, 'text-anchor': 'middle'}, name)
        description = f'Vertex {name}; game metadata unavailable'
    description += ''.join(' · ' + _violation_title(l, v) for l, v in _violations(view, 'vertex', vertex['id']))
    _svg(group, 'title', text=description)
    return caption


def _boundary(vertex, dx, dy):
    """Intersect the ray towards the adjacent control point with the owner polygon."""
    x, y = vertex['xy']
    if vertex['owner'] == 0:
        scale = max(abs(dx), abs(dy)) / 20
    else:
        # Each side gives a half-plane ax + by <= 1. The first side hit wins.
        scale = max(((v-y0)*dx + (x0-u)*dy) / (x0*v-y0*u)
                    for (x0, y0), (u, v) in zip(_PENTAGON, _PENTAGON[1:]+_PENTAGON[:1]))
    return (x + dx / scale, y + dy / scale) if scale else (x, y)


def _arrow(cx, cy, x, y, length=8):
    dx, dy = x-cx, y-cy
    distance = hypot(dx, dy)
    scale = min(length/distance, 1)
    dx, dy = dx*scale, dy*scale
    return (f'{x-dx-.4*dy:.5f},{y-dy+.4*dx:.5f} {x:.5f},{y:.5f} '
            f'{x-dx+.4*dy:.5f},{y-dy-.4*dx:.5f}')


def _layout_edges(graph):
    vertices = {v['id']: v for v in graph['vertices']}
    paths = graph['paths'] = []
    parallel = Counter()
    for a, b in graph['edges']:
        source, target = vertices[a], vertices[b]
        x, y = source['xy']
        u, v = target['xy']
        dx, dy = u-x, v-y
        i = parallel[a, b]
        parallel[a, b] += 1
        if a == b:
            r = 42 + 14*i
            left, right = (x-r, y-55-12*i), (x+r, y-55-12*i)
        else:
            # The signed normal reverses with the move, separating opposite arcs.
            bend = .12 + 18*i/hypot(dx, dy)
            left = right = ((x+u)/2-dy*bend, (y+v)/2+dx*bend)
        start = _boundary(source, left[0]-x, left[1]-y)
        end = _boundary(target, right[0]-u, right[1]-v)
        if a != b and any((cx-px)*(px-vx)+(cy-py)*(py-vy) <= 0
                          for (cx, cy), (px, py), (vx, vy) in
                          [(left, start, (x, y)), (right, end, (u, v))]):
            raise ValueError(f'Coordinates too close for edge {a} to {b}')
        d = 'M {:.5f} {:.5f} C {:.5f} {:.5f} {:.5f} {:.5f} {:.5f} {:.5f}'.format(
            *start, *left, *right, *end)
        paths.append((d, _arrow(*right, *end)))


def _edge_marks(paths, colour, width):
    for path, head in paths:
        yield 'path', {'d': path, 'fill': 'none', 'stroke': colour, 'stroke-width': width}, None
        yield 'polygon', {'points': head, 'fill': colour, 'pointer-events': 'none'}, None


def _svg_edges(svg, paths, colour, title=None, width=1):
    for tag, attrs, _ in _edge_marks(paths, colour, width):
        edge = _svg(svg, tag, attrs)
        if title and tag == 'path':
            _svg(edge, 'title', text=title)
        else:
            edge.set('pointer-events', 'none')


def _preview_graph(graph, width, height, legend):
    # Keep the ordinary notebook canvas unless a move or name extends beyond it.
    left = top = 0
    right, bottom = width, height
    if graph['paths']:
        x, y, w, h = _bounds(_edge_marks(graph['paths'], None, 1))
        left, top = min(0, x), min(0, y)
        right, bottom = max(width, x+w), max(height, y+h+legend)
    for vertex in graph['vertices']:
        u = vertex['xy'][0]
        half = _notebook_width(vertex['name'])/2+4
        left, right = min(left, u-half), max(right, u+half)
    graph['origin'] = [left, top]
    graph['size'] = [right-left, bottom-top]


def _check_vertex_ids(vertices):
    # shortcut: JS numbers have 53-bit precision; use string IDs if larger games need them.
    if any(abs(v) > 2**53 - 1 for v in vertices):
        raise ValueError('SVG views require vertex IDs at most 2**53 - 1; renumber this game')


def _unpack_data(value, widget=None):
    return _tree_json.loads(value) if isinstance(value, str) else value


def _layout_nodes(tree):
    """Normalize widget inputs in preorder, retaining original child indices."""
    nodes = []
    ancestors = set()
    stack = [(tree, (), None, [])]
    while stack:
        tree, path, label, siblings = stack.pop()
        if siblings is None:
            ancestors.remove(id(tree))
            continue
        if isinstance(tree, Node):
            tree = tree.to_dict()
        if isinstance(tree, str):
            tree = _tree_json.loads(tree)
        if tree is None:
            continue
        if id(tree) in ancestors:
            raise ValueError('Circular tree')
        ancestors.add(id(tree))
        stack.append((tree, path, label, None))
        if 'schema' in tree or ('tree' in tree and 'children' not in tree):
            stack.append((tree['tree'], path, label, siblings))
            continue
        name = 'ε' + ''.join(str(i + 1) for i in path)
        component = tree.get('component', label)
        label = tree.get('label', label)
        if label is None:
            label = name + (f" (ℓ={tree['h']})" if 'h' in tree else '')
        local = tree.get('local', tree.get('vertices')) or ()
        vertices = set(local)
        for part in 'HTS':
            vertices.update(tree.get(part, ()))
        children = []
        node = dict(label=label or 'ε', name=name, path=list(path), vertices=vertices,
                    component=component, local=sorted(local), priority=tree.get('priority'),
                    h=tree.get('h'), player=tree.get('player'),
                    measure=tree.get('measure', 'priority' in tree or component is not None),
                    children=children, decomposition=tree.get('decomposition', any(p in tree for p in 'HTS')),
                    **{p: sorted(tree.get(p, ())) for p in 'HTS'})
        if 'id' in tree:
            node['id'] = tree['id']
        if node['decomposition']:
            node['local'] = sorted(vertices)
        nodes.append(node)
        siblings.append(node)
        source = tree.get('children', ())
        for i in reversed(range(len(source))):
            child = source[i]
            child_label = None
            if child is not None and 'node' in child:
                child_label, child = child.get('label'), child['node']
                if child is None or not isinstance(child_label, str):
                    raise ValueError(f'Missing child or label at {path + (i,)}')
            stack.append((child, path + (i,), child_label, children))
    return nodes


def _game_layout(game, coordinates):
    vertices = game.vertices
    _check_vertex_ids(vertices)
    custom = coordinates is not None
    if not custom:
        levels = sorted(set(game.priority.values()), reverse=True)
        coordinates = {}
        for row, priority in enumerate(levels):
            group = [v for v in vertices if game.priority[v] == priority]
            for col, v in enumerate(group):
                coordinates[v] = (col * 2 - len(group) + 1, row * 2)
    if set(coordinates) != set(vertices):
        raise ValueError('coordinates must contain every external vertex ID exactly once')
    if any(len(xy) != 2 or not all(isfinite(x) for x in xy) for xy in coordinates.values()):
        raise ValueError('coordinates must be finite (x, y) pairs')
    xs = [xy[0] for xy in coordinates.values()] or [0]
    ys = [xy[1] for xy in coordinates.values()] or [0]
    # Grow dense automatic layers instead of squeezing shapes together.
    width = 680 if custom else max(680, 24*(max(xs)-min(xs)))
    height = 360 if custom else max(360, 36*(max(ys)-min(ys)))
    x0, y0 = min(xs), min(ys)
    sx, sy = width/(max(xs)-x0 or 1), height/(max(ys)-y0 or 1)
    names = _display_names(game)
    data = dict(vertices=[dict(id=v, name=names[v], priority=game.priority[v], owner=game.owner[v],
                               xy=[60+(coordinates[v][0]-x0)*sx, 60+(coordinates[v][1]-y0)*sy])
                          for v in vertices], edges=game.edges)
    if custom:
        for v, other in combinations(data['vertices'], 2):
            x, y = v['xy']
            u, w = other['xy']
            if abs(x-u) < 44 and abs(y-w) < 42:
                raise ValueError(f"Insufficient clearance at coordinates of vertices {v['id']} and {other['id']}")
    _layout_edges(data)
    _preview_graph(data, width+120, height+160, legend=48)
    return data


def _game_svg(self, measure, owner_legend):
    printing = measure is not None
    svg = _svg_root(*self.data['size'], 'Parity game. Squares Even, pentagons Odd.')
    _svg_edges(svg, self.data['paths'],
               '#344152' if printing else '#64748b', width=1.8 if printing else 1)
    if self.outlines:
        by_edge = {}
        for edge, path in zip(self.data['edges'], self.data['paths']):
            by_edge.setdefault(tuple(edge), path)
    for i, layer in enumerate(self.outlines):
        for v in layer['violations']:
            if v['edge'] is not None:
                _svg_edges(svg, [by_edge[tuple(v['edge'])]],
                           layer['colour'], _violation_title(layer, v), 5-i*2)
    captions = {}
    for vertex in self.data['vertices']:
        caption = _svg_vertex(svg, vertex, self, printing)
        if printing:
            captions[vertex['id']] = _text_box(caption.attrib, caption.text, measure, 16)
    if printing:
        for (a, first), (b, second) in combinations(captions.items(), 2):
            x, y, right, bottom = first
            u, v, r, s = second
            if x < r and u < right and y < s and v < bottom:
                raise ValueError(f'Captions of vertices {a} and {b} overlap. Use wider spacing or shorter names.')
        if not (owner_legend or self.highlights or self.outlines):
            return svg
        left, top, _, height = _content_box(svg, measure, 16)
        bottom = top+height
        if owner_legend:
            _svg(svg, 'text', dict(x=left, y=bottom+16), _LEGEND)
            bottom += 24
        for layer in self.highlights + self.outlines:
            width = measure(layer['name'], 16)[0]+12
            _svg(svg, 'rect', dict(x=left, y=bottom, width=width, height=22, fill=_svg_colour(layer['colour'])))
            _svg(svg, 'text', dict(x=left+5, y=bottom+16), layer['name'])
            bottom += 24
        return svg
    _set_box(svg, self.data['origin'] + self.data['size'])
    height = self.data['origin'][1]+self.data['size'][1]
    if owner_legend:
        _svg(svg, 'text', dict(x=8, y=height-30), _LEGEND)
    x = 8
    for layer in self.highlights:
        width = len(layer['name']) * 8 + 12
        _svg(svg, 'rect', dict(x=x, y=height-24, width=width, height=20, fill=_svg_colour(layer['colour'])))
        _svg(svg, 'text', dict(x=x+4, y=height-10), layer['name'])
        x += width + 4
    for layer in self.outlines:
        _svg(svg, 'text', dict(x=x, y=height-36, fill=layer['colour']), layer['name'])
        x += len(layer['name']) * 8 + 12
    return svg


def _place(root, mode, cache, measure=None, game=None):
    preview = measure is None
    if root is None or (preview and (mode != 'tree' or not root['compact'] or 'origin' in root)):
        return root
    measure = measure or _font(_FONT)
    key = mode, measure
    if key not in cache:
        # Only placement changes. Keep the normalized tree and live widget state intact.
        root = dict(root, extent=root['extent'].copy())
        stack, nodes = [root], []
        while stack:
            n = stack.pop()
            nodes.append(n)
            n['children'] = [child.copy() for child in n['children']]
            stack.extend(reversed(n['children']))
        if mode == 'tree':
            _compact_layout(nodes, measure)
        else:
            names = {v['id']: v['name'] for v in root['game']['vertices']}
            _squares(nodes, game, names.__getitem__, lambda text: ceil(measure(text)[0]))
        cache[key] = nodes
    nodes = cache[key]
    root = nodes[0]
    if preview and 'origin' not in root:
        box = _bounds((mark for n in nodes for mark in n['marks']), measure, preview=True)
        root['origin'], root['extent']['compact'] = box[:2], box[2:]
    return root


def _tree_svg(self, measure, owner_legend):
    printing = measure is not None
    if isinstance(self, TreeView):
        data = self._layout(self.mode, measure)
    else:
        # Notebook snapshots contain only serialized traits.
        data = _place(_unpack_data(self.data), self.mode, {})
    if data is None:
        svg = _svg_root(140 if printing else 300, 40, 'Empty tree')
        _svg(svg, 'text', dict(x=8, y=24), '∅ — empty tree')
    else:
        compact = self.mode == 'tree' and (printing or data['compact'])
        svg = _svg_root(*data['extent'][self.mode],
                        'Nested squares. Squares Even, pentagons Odd.' if self.mode == 'squares'
                        else data.get('description', 'Ordered tree'))
        aggregate = 'counts' in data
        if compact and not printing:
            _set_box(svg, data['origin'] + data['extent']['compact'])
            svg.set('style', f"max-width:100%;background:white;font:14px {_FONT}")
        if aggregate:
            svg.set('style', svg.get('style') + f";min-width:{svg.get('width')}px")
            if self.mode == 'squares':
                svg.set('aria-label', 'Nested H/T/S vertex counts')

        def outline(group, n, attrs):
            hot = self.hovered_path == n['path']
            selected = self.selected == n['path']
            for layer, violation in _violations(self, 'path', n['path']):
                ring = _svg(group, 'rect', dict(attrs, fill='none', stroke=layer['colour'], **{'stroke-width': 7}))
                _svg(ring, 'title', text=_violation_title(layer, violation))
            _svg(group, 'rect', dict(attrs, stroke='#c026d3' if hot else '#dc2626' if selected else '#64748b',
                 **{'data-node-outline': json.dumps(n['path'], separators=(',', ':')),
                    'stroke-width': 4 if hot or selected else 1}))

        if self.mode == 'squares':
            stack = [(data, svg)]
            while stack:
                n, parent = stack.pop()
                group = _svg(parent, 'g', {'data-path': json.dumps(n['path'], separators=(',', ':'))})
                for part in 'HTS':
                    x, y, w, h = n['regions'][part]
                    _svg(group, 'rect', dict(x=x, y=y, width=w, height=h,
                        fill=_PART_COLOURS[part], stroke='#64748b', **{'class': f'part-{part}'}))
                    text = f"{part} {n['counts'][part]}" if aggregate else part
                    label = _svg(group, 'text', {'x': x+5, 'y': y+16, 'pointer-events': 'none'}, text)
                    _svg(label, 'tspan', {} if printing else {'baseline-shift': 'super', 'font-size': 9}, n['name'])
                if n['children']:
                    children = _svg(group, 'g')
                    stack.extend((child, children) for child in reversed(n['children']))
                x, y, w, h = n['box']
                outline(group, n, dict(x=x, y=y, width=w, height=h, fill='none', **{'pointer-events': 'none'}))
                _svg(group, 'title', text=n['label'] + ''.join(' · ' + _violation_title(l, v) for l, v in _violations(self, 'path', n['path'])))
            graph = data['game']
            bottom = data['extent']['squares'][1]
            if self.edges and 'paths' in graph:
                if not printing:
                    _set_box(svg, graph['origin'] + graph['size'])
                    bottom = graph['origin'][1]+graph['size'][1]
                _svg_edges(svg, graph['paths'],
                           '#475569' if printing else '#94a3b8', width=1.5 if printing else 1)
            for vertex in graph['vertices']:
                _svg_vertex(svg, vertex, self, printing)
            if not aggregate and owner_legend:
                _svg(svg, 'text', dict(x=5, y=bottom-8), _LEGEND)
        elif compact:
            stack = [data]
            while stack:
                n = stack.pop()
                stack.extend(reversed(n['children']))
                group = _svg(svg, 'g', {'data-path': json.dumps(n['path'], separators=(',', ':'))})
                for tag, attrs, text in n['marks']:
                    _svg(group, tag, attrs, text)
                x, y = n['point']
                if self.hovered_path == n['path'] or self.selected == n['path'] or _violations(self, 'path', n['path']):
                    outline(group, n, dict(x=x-8, y=y-8, width=16, height=16, fill='none'))
                _svg(group, 'title', text=n['label'] + (' ' + json.dumps(n['rank'], separators=(',', ':')) if 'rank' in n else ''))
        else:
            stack = [(data, iter(data['children']))]
            while stack:
                n, children = stack[-1]
                x, y = n['xy']
                child = next(children, None)
                if child is not None:
                    u, v = child['xy']
                    _svg(svg, 'line', dict(x1=x, y1=y, x2=u, y2=v, stroke='#94a3b8'))
                    stack.append((child, iter(child['children'])))
                    continue
                stack.pop()
                group = _svg(svg, 'g', {'data-path': json.dumps(n['path'], separators=(',', ':'))})
                width = n.get('box_width', 116)
                outline(group, n, dict(x=x-width//2, y=y-17, width=width, height=34, rx=5, fill='#dbeafe'))
                _svg(group, 'text', {'x': x, 'y': y+4, 'text-anchor': 'middle', 'pointer-events': 'none'}, n['label'])
                title = n['label'] if aggregate else f"{n['label']}: {', '.join(map(str, n['vertices']))}"
                _svg(group, 'title', text=title + ''.join(' · ' + _violation_title(l, v) for l, v in _violations(self, 'path', n['path'])))
    return svg


def _mode(value, occupied):
    if value == 'boxes':
        warnings.warn("mode='boxes' is deprecated, use mode='squares'", DeprecationWarning, stacklevel=3)
        value = 'squares'
    if value not in ('tree', 'squares'):
        raise ValueError("mode must be 'tree' or 'squares'")
    if occupied and value != 'tree':
        raise ValueError("Occupied hosts require mode='tree'")
    return value


class _Drawing:
    def __init__(self, **state):
        self.highlights, self.outlines, self.hovered = [], [], []
        self.selected = self.hovered_path = None
        for key, value in state.items():
            setattr(self, key, value)

    @property
    def data(self):
        return self._layout(self.mode) if self.kind == 'tree' else self._root

    @data.setter
    def data(self, value):
        self._root = value

    @property
    def mode(self):
        return self._mode

    @mode.setter
    def mode(self, value):
        self._mode = _mode(value, self._options['occupied'] is not None)

    def show_check(self, verdict, player, path=()):
        """Replace one player's AD violation outlines; a successful check clears them."""
        if player not in (0, 1):
            raise ValueError('player must be 0 or 1')
        layer = dict(player=player, name=('Even', 'Odd')[player] + ' AD violation',
                     colour=_VIOLATION_COLOURS[player], violations=[
                         dict(condition=v.condition.name, path=list(path + v.path),
                              vertex=v.vertex, edge=None if v.edge is None else list(v.edge))
                         for v in verdict.violations])
        self.outlines = [l for l in self.outlines if l['player'] != player] + ([layer] if layer['violations'] else [])

    def _static_svg(self, owner_legend=True):
        return _ascii(_serialize_svg(_render(self, None, owner_legend)))

    def to_svg(self, *beside, width_mm=None, min_pt=7, font_family=_FONT, owner_legend=True):
        """Return notebook SVG or set a physical width for a print figure."""
        if width_mm is None:
            if beside:
                raise ValueError('Side by side export needs width_mm')
            if font_family != _FONT:
                raise ValueError('Print fonts need width_mm')
            return self._static_svg(owner_legend)
        if not all(isfinite(x) and x > 0 for x in (width_mm, min_pt)):
            raise ValueError('width_mm and min_pt must be finite and positive')
        measure = _font(font_family)
        panels = []
        hosts = {}
        for view in (self, *beside):
            panel = _render(view, measure, owner_legend)
            panels.append(panel)
            del panel.attrib['style']
            panel.set('font-family', font_family)
            panel.set('stroke-linejoin', 'round')
            _crop(panel, measure)
            if beside and view.kind == 'tree' and view.mode == 'tree' and view._root and 'host' in view._root:
                hosts.setdefault(view._root['host'], []).append(panel)
        for group in hosts.values():
            if len(group) < 2:
                continue
            boxes = [list(map(float, p.get('viewBox').split())) for p in group]
            left = min(x for x, _, _, _ in boxes)
            right = max(x+w for x, _, w, _ in boxes)
            for panel, (_, y, _, h) in zip(group, boxes):
                _set_box(panel, [left, y, right-left, h])
        # Limit the physical head to the available approach on very short moves.
        width = sum(float(p.get('width')) for p in panels)+22*len(beside)
        length = min(12, 4.5*width*25.4/(72*width_mm))
        for panel in panels:
            heads = panel.findall('polygon')
            if heads:
                for curve, head in zip(panel.findall('path'), heads):
                    head.set('points', _arrow(*map(float, curve.get('d').split()[-4:]), length))
                _crop(panel, measure)
        svg = _row(panels) if beside else panels[0]
        _, _, width, height = map(float, svg.get('viewBox').split())
        size = min((float(p.get('font-size')) for p in panels if p.find('.//text') is not None),
                   default=float('inf'))
        minimum = ceil(10*width*min_pt*25.4/(72*size))/10
        if width_mm < minimum:
            raise ValueError(f'At {min_pt} pt this drawing needs at least {minimum} mm width')
        svg.set('width', f'{width_mm}mm')
        svg.set('height', f'{width_mm*height/width:.8f}mm')
        return _ascii(_serialize_svg(svg))

    def save(self, path, *beside, width_mm=None, min_pt=7, font_family=_FONT, owner_legend=True):
        """Write SVG or PDF, optionally placing additional views to the right."""
        path = Path(path)
        suffix = path.suffix.lower()
        if suffix not in ('.svg', '.pdf'):
            raise ValueError('Use a .svg or .pdf filename')
        data = self.to_svg(*beside, width_mm=width_mm, min_pt=min_pt,
                           font_family=font_family, owner_legend=owner_legend).encode()
        if suffix == '.pdf':
            try:
                from cairosvg.surface import PDFSurface, cairo
            except ImportError as error:
                raise ImportError('PDF export needs CairoSVG') from error

            class PrintPDF(PDFSurface):
                def _create_surface(self, width, height):
                    surface, w, h = super()._create_surface(width, height)
                    surface.set_metadata(cairo.PDF_METADATA_CREATE_DATE, '1970-01-01T00:00:00Z')
                    return surface, w, h

            data = PrintPDF.convert(bytestring=data)
        output = NamedTemporaryFile(dir=path.parent, delete=False)
        temporary = Path(output.name)
        try:
            with output:
                output.write(data)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def _render(view, measure, owner_legend):
    render = _game_svg if view.kind == 'game' else _tree_svg
    svg = render(view, measure, owner_legend)
    if measure:
        svg.set('font-size', '16' if view.kind == 'game' else '14')
    return svg


def _crop(panel, measure):
    _set_box(panel, _content_box(panel, measure, float(panel.get('font-size'))))


def _set_box(panel, box):
    panel.set('viewBox', ' '.join(map(str, box)))
    panel.set('width', str(box[2]))
    panel.set('height', str(box[3]))


def _row(panels):
    width = height = 0
    row = _svg_root(0, 0, 'Side by side views')
    del row.attrib['style']
    for panel in panels:
        w, h = float(panel.get('width')), float(panel.get('height'))
        panel.set('x', str(width))
        row.append(panel)
        width += w+22
        height = max(height, h)
    row.set('viewBox', f'0 0 {width-22} {height}')
    return row


class GameView(_Drawing):
    """Parity game; coordinates map external IDs to (x, y), scaled to the view.

    The default deterministic layout groups vertices by input priority.
    ``highlight(vertices, colour, name)`` replaces a named highlight layer.
    ``selected`` is the clicked external vertex ID (or None).
    """

    def __init__(self, game, coordinates=None, **kwargs):
        self.game = game
        data = _game_layout(game, coordinates)
        super().__init__(kind='game', data=data, **kwargs)

    def highlight(self, vertices, colour='#bfdbfe', name='selection'):
        vertices = sorted(set(vertices))
        if not set(vertices) <= set(self.game.vertices):
            raise ValueError('highlight contains an unknown vertex')
        self.highlights = [s for s in self.highlights if s['name'] != name] + [
            dict(name=name, vertices=vertices, colour=colour)]


class TreeView(_Drawing):
    """H/T/S Node/dict, genstree document, or progress-measure prefix tree.

    Decompositions with at most 40 vertices and depth 4 (root depth 0) default
    to ``squares``; other trees use ``tree``. Assign ``tree`` to refresh.
    Compact node links show local names or IDs, or counts with aggregate=True.
    Pass occupied=record to mark the finite PM paths on a genstree host.
    Physical-width exports always use compact node links in tree mode.
    Pass a GameView or ``game=`` for vertex shapes, priorities, and game edges.
    ``edges=False`` hides arrows; squares omit them above 200 visible edges.
    ``selected`` and ``hovered_path`` are zero-based child-index paths.
    """

    def __init__(self, tree=None, game_view=None, mode=None, *, game=None, edges=True,
                 aggregate=False, compact=False, occupied=None, **kwargs):
        self.game_view = game_view
        self._game = game_view.game if game_view is not None else game
        if self._game is not None:
            _check_vertex_ids(self._game.vertices)
        self._auto_mode = mode is None
        self._options = dict(aggregate=aggregate, compact=compact, occupied=occupied)
        self._choosing_mode = False
        self._print_cache = {}
        self._root = data = _tree_layout(tree, self._game, **self._options)
        super().__init__(kind='tree', data=data, edges=edges,
                         mode=mode or (data['default_mode'] if data else 'squares'), **kwargs)

    @property
    def tree(self):
        return self.data

    @tree.setter
    def tree(self, value):
        root = _tree_layout(value, self._game, **self._options)
        mode = (root['default_mode'] if root else 'squares') if self._auto_mode else self.mode
        cache = {}
        data = _place(root, mode, cache)
        self._root, self._print_cache = root, cache
        self.hovered_path = None
        self.hovered = []
        self.data = data
        if self._auto_mode:
            self._choosing_mode = True
            self.mode = mode
            self._choosing_mode = False

    def _layout(self, mode, measure=None):
        return _place(self._root, mode, self._print_cache, measure, self._game)
