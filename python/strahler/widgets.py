"""Offline SVG views. Install strahler[notebooks] for interactive widgets."""

from html import escape
import json

try:
    import anywidget
    import traitlets as t
    from ipywidgets import VBox, HBox, Layout
except ImportError:
    anywidget = None
    VBox = object

from . import _tree_json
from . import drawing
from .drawing import _OWNER_STYLES, _ascii, _unpack_data
from ._widget_state import TraceCursor

__all__ = ['GameView', 'TreeView', 'Stepper']


_CSS = """
.strahler { font: 14px system-ui, sans-serif; color: #182538; background: #fff;
  padding: 8px; border: 1px solid #b7c4d3; border-radius: 6px; overflow: auto; }
.strahler button, .strahler select, .strahler textarea { font: inherit; margin: 3px; }
.strahler button { cursor: pointer; } .strahler button:focus-visible,
.strahler [tabindex]:focus-visible { outline: 3px solid #2563eb; }
.strahler svg { min-width: 300px; max-width: 100%; }
.strahler text { fill: #182538; font: 12px system-ui, sans-serif; }
.strahler .compact text { font: 14px "Noto Sans Mono", monospace; }
.strahler pre { white-space: pre-wrap; max-height: 240px; overflow: auto; }
.strahler .current { background: #fef08a; } .strahler .badge { padding: 6px; border-left: 5px solid #b45309; }
.strahler .ok { border-color: #15803d; } .strahler .timeline { width: 100%; height: 36px; }
"""

_ESM = r"""
const NS = 'http://www.w3.org/2000/svg';
function violations(model, field, value) {
  return model.get('outlines').flatMap(layer => layer.violations.filter(v => JSON.stringify(v[field]) === JSON.stringify(value)).map(v => [layer,v]));
}
function violationTitle(layer, v) { return `${layer.name}: ${v.condition} at node ${JSON.stringify(v.path)}`; }

function element(tag, text, parent) {
  const e = document.createElement(tag);
  if (text !== null) e.textContent = text;
  if (['button','input','select'].includes(tag)) e.setAttribute('data-control',text || tag);
  if (parent) parent.append(e);
  return e;
}
function svgElement(tag, attrs, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  parent.append(e);
  return e;
}
function interactive(e, label, action) {
  e.setAttribute('tabindex', '0'); e.setAttribute('role', 'button');
  e.setAttribute('aria-label', label);
  e.onclick = event => { event.stopPropagation(); action(); };
  e.onkeydown = event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); event.stopPropagation(); action(); } };
}
function vertexAttrs(model, id) {
  let fill = '#fff';
  for (const set of model.get('highlights')) if (set.vertices.includes(id)) fill = set.colour;
  const hot = model.get('hovered').includes(id), selected = model.get('kind') === 'game' && model.get('selected') === id;
  return {fill, stroke:hot ? '#c026d3' : selected ? '#dc2626' : '#182538', 'stroke-width':hot || selected ? 4 : 1.5};
}
function vertex(model, v, svg, painters) {
  const [x,y] = v.xy, group = svgElement('g', {'data-vertex':v.id}, svg);
  const style = model.get('owner_styles')[v.owner], name = v.name || String(v.id);
  if (style) {
    const shape = svgElement(style.shape, {...style.attrs, transform:`translate(${x} ${y})`}, group);
    painters.push(() => { for (const [k,value] of Object.entries(vertexAttrs(model,v.id))) shape.setAttribute(k,value); });
    const failed = violations(model,'vertex',v.id);
    failed.forEach(([layer,violation],i) => {
      const ring = svgElement(style.shape, {...style.attrs,transform:`translate(${x} ${y}) scale(${1.18+i*.15})`,fill:'none',stroke:layer.colour,'stroke-width':3},group);
      svgElement('title',{},ring).textContent = violationTitle(layer,violation);
    });
    svgElement('text', {x,y:y+4,'text-anchor':'middle'}, group).textContent = v.priority;
    svgElement('text', {x,y:y+31,'text-anchor':'middle'}, group).textContent = name;
  } else svgElement('text', {x,y:y+4,'text-anchor':'middle'}, group).textContent = name;
  const description = (style ? `${name}: priority ${v.priority}, ${style.player} (${style.label})` : `Vertex ${name}; game metadata unavailable`) + violations(model,'vertex',v.id).map(([l,v])=>' · '+violationTitle(l,v)).join('');
  svgElement('title', {}, group).textContent = description;
  if (model.get('kind') === 'game') interactive(group, `Select vertex ${description}`, () => { model.set('selected',v.id); model.save_changes(); });
  else group.setAttribute('pointer-events','none');
}
function gameEdges(svg, paths, colour, title=null, width=1) {
  for (const [d,points] of paths) {
    const edge = svgElement('path', {d,fill:'none',stroke:colour,'stroke-width':width},svg);
    svgElement('polygon',{points,fill:colour,'pointer-events':'none'},svg);
    if(title)svgElement('title',{},edge).textContent=title;
    else edge.setAttribute('pointer-events','none');
  }
}
function game(model, el) {
  const d = model.get('data'), painters = [];
  const svg = svgElement('svg', {viewBox:[...d.origin,...d.size].join(' '),role:'group','aria-label':'Parity game. Squares Even, pentagons Odd.'}, el);
  gameEdges(svg,d.paths,'#64748b');
  for (const [i,layer] of model.get('outlines').entries()) for (const v of layer.violations) if(v.edge) {
    const index = d.edges.findIndex(([a,b]) => a === v.edge[0] && b === v.edge[1]);
    gameEdges(svg,[d.paths[index]],layer.colour,violationTitle(layer,v),5-i*2);
  }
  for (const v of d.vertices) vertex(model,v,svg,painters);
  const legend = element('div','Square: Even · Pentagon: Odd · ',el);
  for (const set of model.get('highlights')) { const label = element('span',`${set.name}  `,legend); label.style.backgroundColor = set.colour; }
  for (const layer of model.get('outlines')) { const label=element('span',layer.name+'  ',legend); label.style.color=layer.colour; }
  return () => painters.forEach(paint => paint());
}
function widgetData(model) {
  const data = model.get('data');
  return typeof data === 'string' ? JSON.parse(data) : data;
}
function tree(model, el) {
  const root = widgetData(model), painters = [];
  const select = element('select', null, el);
  select.setAttribute('aria-label', 'Tree layout');
  for (const value of root?.occupied === undefined ? ['squares', 'tree'] : ['tree']) { const o = element('option', value === 'squares' ? 'Nested squares' : 'Node-link tree', select); o.value = value; }
  select.value = model.get('mode');
  select.onchange = () => { model.set('mode', select.value); model.save_changes(); };
  if (!root) { element('p', '∅ — empty tree', el); return () => {}; }
  const hover = (e, n) => {
    e.setAttribute('data-path', JSON.stringify(n.path));
    const enter = () => { model.set('hovered_path', n.path); model.set('hovered', n.vertices); model.save_changes(); };
    const leave = () => { model.set('hovered_path', null); model.set('hovered', []); model.save_changes(); };
    e.onpointerover = event => { event.stopPropagation(); enter(); };
    e.onpointerout = event => { event.stopPropagation(); if (!e.contains(event.relatedTarget)) leave(); };
    e.onfocus = enter; e.onblur = leave;
    interactive(e, `Tree node ${n.label}`, () => {
      if (JSON.stringify(model.get('selected')) === JSON.stringify(n.path)) model.send({command:'select',path:n.path});
      else { model.set('selected', n.path); model.save_changes(); }
    });
  };
  const outline = (g, n, attrs) => {
    for (const [layer,v] of violations(model,'path',n.path)) {
      const ring=svgElement('rect',{...attrs,fill:'none',stroke:layer.colour,'stroke-width':7},g);
      svgElement('title',{},ring).textContent=violationTitle(layer,v);
    }
    const rect = svgElement('rect', {...attrs,'data-node-outline':JSON.stringify(n.path)},g);
    painters.push(() => {
      const hot = JSON.stringify(model.get('hovered_path')) === JSON.stringify(n.path);
      const selected = JSON.stringify(model.get('selected')) === JSON.stringify(n.path);
      rect.setAttribute('stroke',hot ? '#c026d3' : selected ? '#dc2626' : compact ? 'none' : '#64748b');
      rect.setAttribute('stroke-width',hot || selected ? 4 : 1);
    });
  };
  const compact = select.value === 'tree' && root.compact;
  if (compact && !root.marks) {
    model.send({command:'preview'});
    return () => {};
  }
  const graph = select.value === 'squares' && model.get('edges') && root.game.paths ? root.game : null;
  const [width,height] = graph ? graph.size : root.extent[compact ? 'compact' : select.value];
  const origin = graph ? graph.origin : compact ? root.origin : [0,0];
  const svg = svgElement('svg', {viewBox:[...origin,width,height].join(' '),role:'group','aria-label':select.value === 'squares' ? 'Nested squares. Squares Even, pentagons Odd.' : root.description || 'Ordered tree'},el);
  if (root.counts) {
    svg.style.minWidth = width + 'px';
    if (select.value === 'squares') svg.setAttribute('aria-label', 'Nested H/T/S vertex counts');
  }
  if (select.value === 'squares') {
    const stack = [[root, svg]];
    while (stack.length) {
      const [n, parent] = stack.pop();
      const outer = svgElement('g', {}, parent); hover(outer,n);
      for (const part of ['H','T','S']) {
        const [x,y,w,h] = n.regions[part];
        svgElement('rect', {x,y,width:w,height:h,fill:root.colours[part],stroke:'#64748b',class:`part-${part}`},outer);
        const label = svgElement('text',{x:x+5,y:y+16,'pointer-events':'none'},outer);
        label.textContent = n.counts ? part + ' ' + n.counts[part] : part;
        svgElement('tspan',{'baseline-shift':'super','font-size':9},label).textContent = n.name;
      }
      if (n.children.length) {
        const children = svgElement('g',{},outer);
        for (let i=n.children.length-1;i>=0;i--) stack.push([n.children[i],children]);
      }
      const [x,y,w,h] = n.box;
      outline(outer,n,{x,y,width:w,height:h,fill:'none','pointer-events':'none'});
      svgElement('title',{},outer).textContent = n.label + violations(model,'path',n.path).map(([l,v])=>' · '+violationTitle(l,v)).join('');
    }
    if (graph) gameEdges(svg,graph.paths,'#94a3b8');
    for (const v of root.game.vertices) vertex(model,v,svg,painters);
    if (!root.counts) svgElement('text',{x:5,y:origin[1]+height-8},svg).textContent = 'Square: Even · Pentagon: Odd';
  } else if (compact) {
    svg.setAttribute('class','compact');
    svg.style.minWidth = width + 'px';
    const stack = [root];
    while (stack.length) {
      const n = stack.pop(), [x,y] = n.point;
      for (let i=n.children.length-1;i>=0;i--) stack.push(n.children[i]);
      const g = svgElement('g',{},svg); hover(g,n);
      for (const [tag,attrs,text] of n.marks) {
        const mark = svgElement(tag,attrs,g);
        if (text !== null) mark.textContent = text;
      }
      outline(g,n,{x:x-8,y:y-8,width:16,height:16,fill:'transparent'});
      svgElement('title',{},g).textContent = n.label + (n.rank ? ' '+JSON.stringify(n.rank) : '');
    }
  } else {
    const stack = [[root, root.children.values()]];
    while (stack.length) {
      const [n, children] = stack[stack.length-1];
      const [x,y] = n.xy;
      const {value:child, done} = children.next();
      if (!done) {
        svgElement('line',{x1:x,y1:y,x2:child.xy[0],y2:child.xy[1],stroke:'#94a3b8'},svg);
        stack.push([child, child.children.values()]);
        continue;
      }
      stack.pop();
      const g = svgElement('g',{},svg); hover(g,n);
      const width = n.box_width || 116;
      outline(g,n,{x:x-Math.floor(width/2),y:y-17,width,height:34,rx:5,fill:'#dbeafe'});
      svgElement('text',{x,y:y+4,'text-anchor':'middle','pointer-events':'none'},g).textContent = n.label;
      svgElement('title',{},g).textContent = (n.counts ? n.label : `${n.label}: ${n.vertices.join(', ')}`) + violations(model,'path',n.path).map(([l,v])=>' · '+violationTitle(l,v)).join('');
    }
  }
  return () => painters.forEach(paint => paint());
}
function controls(model, el) {
  const d = widgetData(model);
  const send = (command, extra={}) => model.send({command,...extra});
  for (const [label, command] of [['Back','back'],['Step','step'],['Run to end','end']]) {
    element('button',label,el).onclick = () => send(command);
  }
  const kinds = element('select',null,el); kinds.setAttribute('aria-label','Next event kind');
  for (const k of d.kinds) element('option',k,kinds).value=k;
  kinds.value = model.get('next_kind');
  kinds.onchange = () => { model.set('next_kind', kinds.value); model.save_changes(); };
  element('button','Next event of kind',el).onclick = () => send('next',{kind:kinds.value});
  for (const kind of ['call','return','check']) if(d.kinds.includes(kind)) {
    element('button','Next '+kind,el).onclick=()=>send('next',{kind});
  }
  const slider = element('input',null,el); slider.type='range'; slider.min=0; slider.max=d.length-1; slider.value=d.index;
  slider.style.width='100%'; slider.setAttribute('aria-label','Trace position');
  slider.onchange=()=>send('seek',{index:Number(slider.value)});
  element('div','Timeline (sampled): hover a tick for its event name; purple means check.',el);
  const timeline=svgElement('svg',{viewBox:'0 0 1000 32',class:'timeline',role:'img','aria-label':'Event timeline; purple ticks mark checks'},el);
  // A bounded number of ticks keeps 100k-event traces cheap to render.
  for (const tick of d.ticks) {
    const x=1000*tick.index/Math.max(1,d.length-1);
    const line=svgElement('line',{x1:x,x2:x,y1:0,y2:tick.kind==='check'?30:14,stroke:tick.kind==='check'?'#a21caf':'#94a3b8'},timeline);
    svgElement('title',{},line).textContent=`${tick.index}: ${tick.kind}`;
    line.onclick=()=>send('seek',{index:tick.index});
  }
  svgElement('line',{x1:1000*d.index/Math.max(1,d.length-1),x2:1000*d.index/Math.max(1,d.length-1),y1:0,y2:32,stroke:'#dc2626','stroke-width':3},timeline);
  element('strong',`${d.index} / ${d.length-1}: ${d.event.event}`,el);
  element('pre',d.event_summary ?? JSON.stringify(d.event,null,2),el);
  element('strong','Call stack',el);
  element('pre',d.stack.join('\n') || '(outside recursive calls)',el);
  element('p',d.note,el);
  const code=element('div',null,el);
  d.pseudocode.forEach((line,i)=>{const row=element('pre',`${i+1}. ${line}`,code);if(i===d.line)row.className='current';});
  for (const badge of d.badges) {
    const box=element('div',null,el); box.className='badge'+(badge.ok?' ok':'');
    const claim=badge.claim;
    element('div',`${badge.player===0?'Even':'Odd'} — algorithm claim: `+(claim?`${claim.event.is_attractor_decomposition?'✔':'✘'} at step ${claim.index}, path ${JSON.stringify(claim.event.path)}, G={${claim.event.subgame.join(',')}}`:'no check event yet'),box);
    element('div',`Independent: ${badge.ok?'✔':'✘'} ${badge.status} on G={${badge.domain.join(',')}}; condition ${badge.condition}; path ${JSON.stringify(badge.path)}; vertex ${badge.vertex === null ? '—' : badge.vertex}. ${badge.message}`,box);
    if(badge.problems.length)element('pre','Materializer: '+JSON.stringify(badge.problems),box);
  }
}
export default { render({model,el}) {
  el.classList.add('strahler');
  let paint = () => {};
  const draw=()=>{
    const focused=el.contains(document.activeElement)?document.activeElement:null;
    const attribute=focused && focused.hasAttribute('data-vertex')?'data-vertex':'data-control';
    const active=focused?focused.getAttribute(attribute):null;
    el.replaceChildren();
    const kind=model.get('kind');
    if(kind==='game')paint=game(model,el);else if(kind==='tree')paint=tree(model,el);else { controls(model,el); paint=()=>{}; }
    paint();
    if(active!==null){const node=Array.from(el.querySelectorAll(`[${attribute}]`)).find(e=>e.getAttribute(attribute)===active);if(node)node.focus();}
  };
  const fields=model.get('kind')==='tree'?['data','mode','edges','outlines']:['data','outlines'];
  const paintFields=['hovered','hovered_path','selected'];
  // Game legends also change when highlight layers change.
  const highlights=()=>{if(model.get('kind')==='game')draw();else paint();};
  const repaint=()=>paint();
  for(const field of fields)model.on('change:'+field,draw);
  for(const field of paintFields)model.on('change:'+field,repaint);
  model.on('change:highlights',highlights);
  draw();
  return ()=>{
    for(const field of fields)model.off('change:'+field,draw);
    for(const field of paintFields)model.off('change:'+field,repaint);
    model.off('change:highlights',highlights);
  };
}};
"""


def _wire_data(value, widget):
    # The comm buffer scanner recursively visits dicts and lists.
    if value and (widget.kind == 'tree' or 'result' in value.get('event', {})):
        return _tree_json.dumps(value)
    return value


if anywidget is None:
    GameView, TreeView = drawing.GameView, drawing.TreeView
else:
    class _View(drawing._Drawing, anywidget.AnyWidget):
        # Traitlets owns state initialization in the live views.
        __init__ = anywidget.AnyWidget.__init__
        _esm = _ESM
        _css = _CSS
        kind = t.Unicode().tag(sync=True)
        data = t.Any(allow_none=True).tag(sync=True, to_json=_wire_data, from_json=_unpack_data)
        hovered = t.List(t.Int()).tag(sync=True)
        highlights = t.List(t.Dict()).tag(sync=True)
        outlines = t.List(t.Dict()).tag(sync=True)
        selected = t.Any(allow_none=True).tag(sync=True)
        mode = t.Enum(['squares', 'tree', 'boxes'], default_value='squares').tag(sync=True)
        edges = t.Bool(True).tag(sync=True)
        hovered_path = t.Any(allow_none=True).tag(sync=True)
        owner_styles = t.Dict(_OWNER_STYLES).tag(sync=True)
        next_kind = t.Unicode('call').tag(sync=True)

        @t.validate('mode')
        def _validate_mode(self, proposal):
            return drawing._mode(proposal['value'], self.kind == 'tree' and self._options['occupied'] is not None)

        def _repr_mimebundle_(self, **kwargs):
            bundle = super()._repr_mimebundle_(**kwargs)
            if bundle is None:
                return None
            data = bundle[0] if isinstance(bundle, tuple) else bundle
            if self.kind in ('game', 'tree'):
                data.update({'image/svg+xml': self._static_svg(),
                             'text/plain': 'Parity game' if self.kind == 'game' else 'Ordered tree'})
            return bundle

    class GameView(drawing.GameView, _View):
        """Interactive parity game."""

    class TreeView(drawing.TreeView, _View):
        """Interactive tree with linked selection and hover."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._links = []
            self.observe(self._hover, names='hovered')
            self.observe(self._remember_mode, names='mode')
            self.on_msg(self._preview_requested)
            if self.game_view is not None:
                self._links.append(t.dlink((self.game_view, 'highlights'), (self, 'highlights')))

        def _preview_requested(self, widget, message, buffers):
            if message.get('command') == 'preview':
                self.data = self._layout('tree')

        def _remember_mode(self, change):
            if not self._choosing_mode:
                self._auto_mode = False

        def link(self, other):
            """Link hover and selected paths; both views must show the same tree."""
            self._links.extend(t.link((self, field), (other, field))
                               for field in ('hovered', 'hovered_path', 'selected'))
            return other

        def close(self):
            for link in getattr(self, '_links', []):
                link.unlink()
            self._links = []
            super().close()

        def _hover(self, change):
            if self.game_view is not None:
                self.game_view.hovered = change['new']


_PLAIN = [
    'McNZEven(G, h, ε, ω)  [McNZOdd exchanges players]',
    'If G is empty, return ∅ (paper base: h=0 before priority normalization)',
    'G₁ ← G; i ← 0',
    'Repeat:',
    '  i ← i+1; H_i ← priority-h vertices in Gᵢ',
    '  A_i ← Attr_Even^Gᵢ(H_i)',
    '  G′ᵢ ← Gᵢ \\ A_i',
    '  U′_i ← McNZOdd(G′ᵢ, h−1, ω·i, ε)',
    '  A′_i ← Attr_Odd^Gᵢ(U′_i)',
    '  S_Odd(ω·i) ← A′_i \\ U′_i; G_{i+1} ← Gᵢ \\ A′_i',
    'Until G_{i+1} = Gᵢ',
    'H_Even(ε) ← H_i; T_Even(ε) ← A_i \\ H_i',
    'Return Gᵢ',
]
_MEMORY = [
    'McNZFastEven(G, h, ε, ω)  [McNZFastOdd exchanges players]',
    'If the Even candidate at ε restricted to G is an AD:',
    '  Set S_Odd(ω) to G; return G',
    'If the Odd candidate at ω restricted to G is an AD:',
    '  Set S_Even(ε) to G; return ∅',
    'G₁ ← G; i ← 0',
    'Repeat with the next child ω·i:',
    '  H_i ← priority-h vertices; A_i ← Attr_Even^Gᵢ(H_i)',
    '  Set/Move top fibres using A_i and H_i',
    '  Remove the escaping attractor from the retained child (entry correction)',
    '  G′ᵢ ← the resulting child core in Gᵢ',
    '  U′_i ← McNZFastOdd(G′ᵢ, h−1, ω·i, ε)',
    '  S′_i ← Attr_Odd^Gᵢ(U′_i)',
    '  Set S_Odd(ω·i) to S′_i \\ U′_i',
    '  Move S′_i to at least S_Even(ε)',
    '  G_{i+1} ← Gᵢ \\ S′_i',
    'Until the Even candidate restricted to G_{i+1} is an AD',
    'Return G_{i+1}  [corrected subgame index]',
]
_LIFTING = [
    'Build the Strahler host for each player',
    'Initialize the least priority-compatible H/T/S labels',
    'Short-lift an unstable vertex to its next valid label',
    'End the round; repeat until labels stabilize',
    'Adaptive host: raise t and repeat if needed',
    'Iterative shaving: attract certified winners; restart on the remaining game (after preprocessing and earlier shaving rounds)',
    'Materialize and independently check the resulting certificates',
]


def _event_summary(event):
    if 'result' not in event:
        return None
    # Budget one per JSON value plus key/string lengths before the browser pretty-prints it.
    stack = [iter((event,))]
    depth = size = nodes = 0
    while stack:
        try:
            value = next(stack[-1])
        except StopIteration:
            stack.pop()
            continue
        depth = max(depth, len(stack) - 1)
        size += 1
        if isinstance(value, dict):
            nodes += 'children' in value
            size += sum(map(len, value))
            stack.append(iter(value.values()))
        elif isinstance(value, list):
            stack.append(iter(value))
        elif isinstance(value, str):
            size += len(value)
    if depth > 64 or size > 16_384:
        return f'Event details truncated (JSON depth {depth}, witness node count {nodes}).'
    return None


def _controls_html(data):
    data = _unpack_data(data)
    def paragraph(text):
        return '<p>' + escape(text) + '</p>'
    html = paragraph(f"{data['index']} / {data['length']-1}: {data['event']['event']}")
    if data.get('event_summary'):
        html += paragraph(data['event_summary'])
    for badge in data['badges']:
        claim = badge['claim']
        player = 'Even' if badge['player'] == 0 else 'Odd'
        text = (f"{claim['event']['is_attractor_decomposition']} at step {claim['index']}, "
                f"path {claim['event']['path']}, G={claim['event']['subgame']}"
                if claim else 'no check event yet')
        html += paragraph(f'{player} — algorithm claim: {text}')
        html += paragraph(f"Independent: {'✔' if badge['ok'] else '✘'} {badge['status']} "
                          f"on G={badge['domain']}; condition {badge['condition']}; "
                          f"path {badge['path']}; vertex {badge['vertex']}. {badge['message']}")
        if badge['problems']:
            html += paragraph('Materializer: ' + json.dumps(badge['problems']))
    return _ascii(html)


class Stepper(VBox):
    """Recorded trace with step/back/next/end/seek and independent badges.

    ``state`` is the public package State. ``verify(player)`` checks the current
    candidate and restriction; ``badges`` keeps recorded claims separately.
    ``call_tree()`` returns a TreeView whose selected call jumps this Stepper.
    Keep trace.game open for as long as the widget is used.
    """

    def __init__(self, run, coordinates=None, checkpoint_interval=None, **kwargs):
        if anywidget is None:
            raise ImportError('Stepper needs: pip install "strahler[notebooks]"')
        self.run = run
        self.cursor = TraceCursor(run, checkpoint_interval)
        self.game_view = GameView(run.game, coordinates)
        self.tree_views = tuple(TreeView(game_view=self.game_view) for _ in range(2))
        self.controls = _View(kind='controls')
        self.controls.next_kind = 'call' if 'call' in self.cursor.kinds else 'lift'
        self.controls.on_msg(self._message)
        super().__init__(children=[self.controls, self.game_view, HBox(self.tree_views,
                         layout=Layout(overflow='auto'))], **kwargs)
        self.seek(0)

    def _repr_mimebundle_(self, **kwargs):
        bundle = super()._repr_mimebundle_(**kwargs)
        bundle['text/plain'] = f"Step {self.index}: {self.state.event['event']}"
        bundle['text/html'] = (_controls_html(self.controls.data) + self.game_view._static_svg() +
                               ''.join(view._static_svg() for view in self.tree_views))
        return bundle

    @property
    def index(self):
        return self.cursor.index

    def seek(self, index):
        self.state = self.cursor.seek(index)
        self.badges = [self.cursor.badge(p) for p in range(2)]
        self.game_view.outlines = []
        backend = self.run.events[0]['algorithm']
        for player, (view, tree) in enumerate(zip(self.tree_views, self.state.trees)):
            if backend == 'lifting':
                tree = self.cursor.candidate(player)[0]
            elif backend.endswith('-sym') and tree is not None and self.state.event['event'] != 'result':
                # Symmetric checks locate nodes by host paths, including gaps.
                tree = self.state.candidate(player)
            view.tree = tree
            verdict = self.cursor.verify(player)
            self.game_view.show_check(verdict, player)
            view.show_check(verdict, player, self.cursor.candidate_path(player))
        self.game_view.highlights = []
        self.game_view.highlight(self.cursor.subgame, '#dbeafe', 'current subgame')
        colours = {'G_i': '#dbeafe', 'A_i': '#bbf7d0', 'H_i': '#fef08a', "U′_i": '#fed7aa', 'side attractor': '#e9d5ff'}
        if self.cursor.stack:
            sets = self.cursor.stack[-1]['sets']
            for name, colour in colours.items():
                if name in sets:
                    self.game_view.highlight(sets[name], colour, name)
        frames = []
        memory = backend.endswith('-sym')
        procedure = 'UnivFast' if backend == 'lifting-sym' else ('McNZFast' if memory else 'McNZ')
        for frame in self.cursor.stack:
            event = frame['event']
            player = 'Even' if event['player'] == 0 else 'Odd'
            frames.append(f"{procedure}{player}(G={event['subgame']}, h={event['h']}, ε={event['paths'][0]}, ω={event['paths'][1]})")
        event = self.state.event
        kind = event['event']
        code = _MEMORY if memory else _PLAIN
        if backend == 'lifting-sym':
            code = list(_MEMORY)
            code[0] = 'UnivFastEven(G, h, ε, ω)  [UnivFastOdd exchanges players]'
            code[16] = 'Continue through all host children; finish with short-lift certification'
        # Trace events group multiple C statements; highlight a semantic block.
        if memory:
            frame = self.cursor.stack[-1] if self.cursor.stack else {}
            previous = frame.get('last_attractor', {})
            lower = frame.get('event', {}).get('player')
            if kind == 'check':
                line = 16 if previous else (1 if event['player'] == lower else 3)
            elif kind == 'attractor':
                line = 7 if event['kind'] == 'top' else (9 if event['player'] == lower else 12)
            elif kind in ('set', 'move', 'labels'):
                line = 8 if previous.get('kind') == 'top' else (9 if previous.get('player') == lower else 14)
            else:
                line = 17 if kind == 'return' else 0
        else:
            line = {'call': 0, 'attractor': 5 if event.get('kind') == 'top' else 8,
                    'set': 11, 'move': 9, 'return': 12}.get(kind, 0)
        if backend == 'lifting':
            code = _LIFTING
            line = {'lift': 2, 'labels': 2, 'round_end': 3, 'result': 6}.get(kind, 0)
            if kind == 'phase':
                line = {'labels_reset': 1, 't_raised': 4, 'shave_applied': 5,
                        'dominion_certified': 6}.get(event['phase'], 0)
        note = 'Yellow marks the current semantic block, not a one-to-one C source line.'
        if memory:
            note += ' Entry correction: allow the higher player’s S fibre (root S = TOP), and remove the escaping attractor before recursion; see docs/symmetric.md.'
        summary = _event_summary(event)
        self.controls.data = dict(index=self.index, length=len(self.run), event_summary=summary,
                                  event=dict(event=kind, step=event['step']) if summary else event,
                                  stack=frames, badges=self.badges, kinds=list(self.cursor.kinds),
                                  pseudocode=code, line=line, ticks=self.cursor.ticks, note=note)
        return self.state

    def step(self):
        return self.seek(min(self.index + 1, len(self.run) - 1))

    def back(self):
        return self.seek(max(0, self.index - 1))

    def next(self, kind='call'):
        return self.seek(self.cursor.next_index(kind))

    def end(self):
        return self.seek(len(self.run) - 1)

    def verify(self, player):
        return self.cursor.verify(player)

    def _message(self, widget, content, buffers):
        command = content.get('command')
        if command == 'seek':
            self.seek(content['index'])
        elif command == 'next':
            self.next(content['kind'])
        elif command in ('step', 'back', 'end'):
            getattr(self, command)()

    def call_tree(self):
        nodes, roots = {}, []
        indices = {}
        for call in self.cursor.calls:
            e = call['event']
            node = dict(label=f"#{call['index']} {'E' if e['player'] == 0 else 'O'} h={e['h']}",
                        vertices=e['subgame'], children=[])
            if call['parent'] is None:
                path = (len(roots),)
                roots.append(node)
            else:
                parent, parent_path = nodes[call['parent']]
                path = parent_path + (len(parent['children']),)
                parent['children'].append(node)
            nodes[call['index']] = node, path
            indices[path] = call['index']
        view = TreeView(dict(label='calls', children=roots), game_view=self.game_view, mode='tree')
        def jump(change):
            if tuple(change['new'] or ()) in indices:
                self.seek(indices[tuple(change['new'])])
        view.observe(jump, names='selected')
        view.on_msg(lambda widget, content, buffers: jump(dict(new=content['path']))
                    if content.get('command') == 'select' else None)
        return view
