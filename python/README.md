# strahler

Python 3.10+ bindings for libstrahler, using only the standard library at runtime.
The package contains a shared C library and pure Python ctypes bindings; it
needs no Python extension module. Linux x86_64 and macOS arm64 are the tested
CI targets. Prebuilt wheels and the notebooks zip are attached to
[GitHub releases](https://github.com/vfluegel/strahler-tree-experiments/releases),
with [pip and uv instructions](../jupyter-examples/README.md). Wheels are not
published to PyPI.

## Install from a checkout

Install a C23 compiler (GCC 14+, Clang 18+, or Apple Clang), a C++20 compiler,
and Python 3.10+. Run from the repository root:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install .
```

With uv:

```sh
uv venv .venv --python 3.10
uv pip install --python .venv/bin/python .
.venv/bin/python -c 'import strahler; print(strahler.version())'
```

Both commands use meson-python and enable `-Dpython=enabled`. CLI installation
is excluded from the wheel. Meson-python bundles `libstrahler` in
`.strahler.mesonpy.libs` beside the package and tags the wheel
`py3-none-<platform>`. Regular Meson installs use the system shared-library
search path. `STRAHLER_LIB` may instead name a library file or a Meson build
directory during development. Importing `strahler` requires libstrahler ABI 1,
which supports `--no-iter-shave` and `--no-prefix-floors`. Older libraries
that lack the ABI marker raise `ImportError` at import time.

## Load, solve, and inspect

```python
from strahler import Game, decompose, check

with Game.from_text('parity 1; 0 2 0 0 "even"; 1 1 1 1 "odd";') as game:
    result = decompose(game, algorithm='zielonka')
    assert result.complete
    print(game.vertices, game.edges, game.names)
    print(result.regions)
    even = result.trees[0]
    print(even.h, even.H, even.T, even.S, even.path)
    assert check(game, even, 0, subgame=result.regions[0]).ok
    print(result.metrics)
    document = result.to_json()  # exact strahler-decomp/1 text
```

`Game.from_file(path)` reads UTF-8 PGSolver text. Vertices are external IDs,
not dense C indices. `vertices` is a tuple of IDs, `edges` a tuple of directed
pairs. `priority`, `owner`, `successors`, and `names` are dictionaries keyed
by ID; successors are tuples, and missing names are `None`. Owners and players
are 0 for Even and 1 for Odd. `start` is the declared/default start ID.
These Python containers describe the native game; editing them does not edit
it. A context manager or `close()` releases the native handle early; otherwise
Python garbage collection releases it. Keep the handle open during all calls,
including calls on other threads.

Supported decomposition algorithms are `lifting` (the CLI default),
`zielonka`, `zielonka-sym`, `lifting-sym` and `exact`. Options follow the CLI.
`decompose(game, 'exact')` minimizes both Strahler numbers without a host.
Its JSON certificate requires both players. It accepts `iter_shave=False`.

```python
with Game.from_file('tests/games/strahler_two.pg') as game:
    result = decompose(game, 'lifting', adaptive_t='incremental', iter_shave=True)
    result = decompose(game, 'lifting', tree_k=1)  # may be partial
    result = decompose(game, 'lifting', search='lexicographic', iter_shave=True)
    result = decompose(game, 'lifting-sym', kary=2, initial_shave='all')
    result = decompose(game, args=['--tree-file=tests/trees/one_child.tree'])
```

Use these calls while `game` is open. Keyword underscores become hyphens.
`True` emits the flag. For `iter_shave` and `prefix_floors`, `False` emits
the corresponding `--no-` flag. Other false values and `None` omit the flag.
Raw `args` are appended.

The CLI defaults also apply in Python. Without host, search or shaving options,
`lifting` uses `skip-chain-scc`, and `lifting-sym` and Strahler PM use
`skip-chain-tab`. All three shave between rounds. PM also uses prefix floors.
Use `decompose(game, 'lifting', iter_shave=False)` for one pass on the full
host. Use `progress_measures(game, iter_shave=False, prefix_floors=False)`
for the original PM ratio queue.

Other host choices include `tree_k` (optionally with
`tree_t`), `kary`, `tree_file`,
`adaptive_t=True`, and `adaptive_t='incremental'`; iterative shaving is
`iter_shave=True`. Symmetric lifting supports adaptive hosts through
`search='lexicographic'`, `search='ratio'`, `search='table'`, or
`search='monotone-tab'`. Symmetric lifting rejects `adaptive_t`.
Both lifting algorithms and Strahler PM accept two skip-chain orders with
`iter_shave=True`. They repeat `(1,0)` while it removes vertices and keep the
residual. Use `search='skip-chain'` to continue at `(2,1)` in lexicographic
order or `search='skip-chain-tab'` to continue in monotone-tab order. Both
skip every `(1,t>0)`. With non-symmetric lifting,
`search='skip-chain-scc'` can try one SCC-rank probe before continuing in
table order. It also requires `iter_shave=True`. Only AD uses the probe because
it helped solve Nester-5, while an empty low probe cost PM a full extra pass
on Keiren games.

`search='lexicographic'` walks `(k,t)` with `k` as the outer loop and
`t=0..floor(log2(n))` as the inner loop. It is available in
`decompose(game, 'lifting', ...)`, `decompose(game, 'lifting-sym', ...)`
and `progress_measures(game, ...)`, with
or without `iter_shave=True`. It uses the theory caps described in
[Notebook 08](../jupyter-examples/08-lexicographic-adaptive-nester.ipynb).
`search='ratio'` uses the same caps and Oink's smallest integer-ratio heap
order from `(1,1)`, skipping `t=0` because its ratio is undefined.
Lexicographic search accepts `start_k=K, start_t=T` to skip earlier pairs
(default `(1,0)`, `K>=1` within the cap, `T` clamped to `floor(log2(n))`);
ratio search rejects these options.
With iterative shaving, a productive round repeats the same `(k,t)` on the
remaining game; the search advances only after a round removes no vertices.
The library manages JSON format and callback traces, so `--format`, `--trace`,
`--help`, and `--version` are not solver options here.

`Result.trees` contains two `Node`/`None` values. Nodes have `h`, frozensets
`H`, `T`, `S`, tuple `children`, and a tuple `path` of zero-based child indices.
`to_dict()` returns the documented `{h,H,T,S,children}` JSON shape.
`regions`, `unresolved`, `complete`, and `metrics` preserve the solver's
claims. `regions[player]` is the dominion covered by that player's returned
attractor decomposition. `data` also contains `initial_won` and iterative
`shaves`; shaved winners have separate certificates outside that dominion.
The notebook metrics tables call its vertex count `dominion`; `won` counts
the union of `regions[player]`, `data['initial_won'][player]`, and every
`shave['attracted'][player]` in `data['shaves']`, once per vertex.
`unresolved` contains vertices neither player's search certified.
`data['parameters']` holds the solver-reported Even/Odd host bounds (`H,K,t`
for Strahler hosts); `data['budget_exhausted']` identifies an adaptive leaf-limit
stop. These come from the same native statistics as `pg2adot --stats`.
Partial results certify their reported regions; they do not decide unresolved
vertices.

## Step forwards and backwards

```python
from strahler import trace

with Game.from_file('tests/games/otj22-fig1.gm') as game:
    run = trace(game, 'zielonka-sym')
    first = run.state(0)             # header, before solver events
    last = run.state(-1)             # final event
    previous = run.state(len(run) - 2)
    assert last.trees == run.result.trees
    for state in run.steps(kind='check'):
        event = state.event
        tree = state.candidate(event['player'], event['path'], event['subgame'])
        actual = check(game, tree, event['player'], subgame=event['subgame'])
        assert actual.ok == event['is_attractor_decomposition']
    for event, actual in run.check_claims():
        assert actual.ok == event['is_attractor_decomposition']
```

Collection is synchronous. `events` contains the `strahler-trace/1` records,
including its header; `len(run)` counts all records. `state(i)` describes both
players immediately after event i. Seeks reuse lazily cached checkpoints
(about 128 on large traces), replaying the intervening events. Returned states remain independent of
later stepping. H/T/S come from set/move/label events, not the result trees.
Unfinished children can be `None`. Root TOP labels remain visible in interim
states; the final state's trees exclude TOP and match the result certificates.
`trace()` requires both players; `player='even'`/`'odd'` and their raw `args`
equivalents raise `ValueError`. Omit `player` or use `player='both'`.
The `exact` algorithm rejects `trace()`.
`state.materialized(player)` obtains that certificate shape at any step.
`state.shaves` retains certificates from earlier iterative rounds.

The full event list stays in memory. Use `trace_limit=N` to bound collection;
exceeding it raises `StrahlerError`, with the observed prefix (ending in
`truncated`) attached as `error.events`. It never reports a truncated run as
complete.

## Check a candidate

`check(game, tree, player, subgame=None, compress=False)` accepts a `Node`,
a tree dict, JSON text, or `None`. The default subgame is the whole game;
pass the candidate's region when checking one winning region. The check is
Definition 1 on the induced subgame, which must be total; it makes no claim
about exits outside that subgame. Empty restrictions are valid. Sets are
restricted first, and error paths refer to the supplied tree before pruning.

Solver trees use normalized priorities, even without `--compress`. The checker
uses the same normalization. Pass `compress=True` for a tree produced with
`compress=True`; `run.check_claims()` does this automatically. `Game.priority`
continues to expose the input priorities.

A `CheckResult` has `ok`, `condition` (a `Condition` IntEnum), tuple `path`,
external `vertex` or `None`, `message`, and tuple `violations`. Each `Violation`
has a named condition, original node path, external vertex and optional directed
edge tuple. Set conditions retain one vertex witness per condition/node; invalid
metadata stops that branch, and dependent checks need total domains. H/T/S
inconsistencies locate every bad entry. The original first-failure fields keep
their meaning. Failed decomposition conditions are
ordinary results. Malformed JSON, unknown IDs, or invalid options raise
`InputError` (also a `ValueError`); solver/I/O/trace failures raise
`StrahlerError` with `status`. Allocation failures raise `MemoryError`.
The condition codes are listed in [the C API reference](../docs/developing.md#c-api-and-python-package).
For example, `result.condition.name` is `'PRIORITY'` for a priority-bound
failure, and `int(result.condition)` retains the C code `4`.

## Progress measures and generated trees

```python
from strahler import progress_measures, genstree, pms_tree, materialize_partial

with Game.from_text('0 2 0 0;') as game:
    measures = progress_measures(game, algorithm='succinct')
    print(measures['rounds'][-1]['trees'])

universal = genstree(k=2, h=3, t=1)   # strahler-tree/1 dict
prefix = pms_tree('0,e|1,e|')         # strahler-pm/1 dict
ordered = pms_tree('1|0|', reorder=True)
```

`progress_measures` supports pg2pmdot's `algorithm='strahler'|'succinct'`,
`k`/`t`, `bits`, `iter_shave`, and preprocessing options. It returns the
existing JSON dict with all rounds, their complete flags, and prefix trees.
`pms_tree` supports `check_order=True` and `reorder=True` (mutually exclusive).
Leaf streams in `pms_tree` and `materialize_partial` are limited to 1025
components per path; deeper paths raise `InputError` before native recursion.

`materialize_partial(game, labels, compress=False)` wraps the C label
materializer and returns a dict containing a candidate `tree` and structural
`problems`. Its small input vocabulary is documented in the C API reference;
a candidate or an empty-core problem is not a validity verdict. Use `check`
for Definition 1.

## Offline drawings and notebook views

Import `GameView` and `TreeView` from `strahler.drawing` to export without
loading Jupyter or widget packages. Install `strahler[notebooks]` for the
interactive versions and `Stepper` in `strahler.widgets`.
The notebooks and checkout/release setup commands are in
[jupyter-examples](../jupyter-examples/README.md).

```python
from strahler.widgets import GameView, TreeView, Stepper

game = Game.from_file('jupyter-examples/otj22-fig1.gm')
view = GameView(game)  # or coordinates={external_id: (x, y), ...}
view.highlight([0, 1], colour='#bbf7d0', name='target')
tree = TreeView(decompose(game, 'zielonka').trees[0], game_view=view)
stepper = Stepper(trace(game, 'zielonka-sym'))
stepper.next('check')
print(stepper.verify(stepper.state.event['player']))
```

`TreeView` also accepts `genstree` and progress-measure prefix-tree JSON.
`mode='squares'|'tree'` selects nested squares or node links. Squares put S in
a full-height right column, with H above T and the children below, from left
to right. Regions grow with their vertex counts; empty regions keep a labelled
band. The default is squares for decompositions with at most 40 vertices and
depth at most 4 (root depth 0), and a tree otherwise. Stepper views choose again
as their decompositions change, until you select a mode explicitly.

Pass `game_view=view` or `game=game` to draw vertices with their priorities and
game edges. Without game metadata, squares show vertex IDs. Even vertices are
squares; Odd vertices are regular pentagons. Both views use the same colours.
Game edges are light grey, behind the vertices; `edges=False` hides them, and
squares omit arrows when more than 200 edges join the displayed vertices.
Hover highlights the node's vertices in the linked game.
`tree.link(other_tree)` shares hover and selection between views of the same
tree, including empty nodes. `mode='boxes'` remains an alias for `squares` for
one release and emits `DeprecationWarning`.
`GameView.selected` is the clicked external vertex ID.
`Stepper` supports `seek(index)`, `step()`, `back()`, `next(kind)`, `end()`,
and a clickable `call_tree()`. Recorded claims are labelled with their event
index and domain, separately from the current independent checker verdict.
Keep the native game open while interacting. All frontend code is inline ESM
and CSS, without CDN imports or runtime network requests.

### Print export

```python
from strahler import Game, genstree, progress_measures
from strahler.drawing import GameView, TreeView

game = Game.from_file('jupyter-examples/otj22-fig1.gm')
GameView(game).save('game.pdf', width_mm=122, min_pt=7,
                    font_family='Nimbus Roman', owner_legend=False)
pm = progress_measures(game, k=2, t=1, initial_shave='none', iter_shave=False,
                       priority_mode='compact', prefix_floors=False)
row = pm['rounds'][0]
even = row['trees'][0]
p = even['parameters']
host = genstree(p['k'], p['depth'] + 1, p['t'])
overlay = TreeView(host, game=game, occupied=even, aggregate=True)
overlay.save('host.svg', width_mm=122)
```

`to_svg()` returns the notebook image. A physical `width_mm` selects print
layout for `to_svg()` and `save()`. Both accept `font_family` (default Noto
Sans Mono) and `owner_legend` (default `True`). Turn the legend off when the
caption explains ownership. Named highlight and violation labels remain.
If text would fall below `min_pt` (default 7), the error gives a usable width
in mm. Pass another view after the filename for a side-by-side figure,
e.g. `path.save('both.pdf', overlay, width_mm=122)`. Panels showing the same
host share a horizontal crop.

Print layout and compact previews measure installed fonts with Fontconfig
(`fc-match`) and the system Cairo library. Missing faces or glyphs give an
error. SVG needs no extra Python package. View it with the same font installed.
PDF needs CairoSVG and embeds the type. A successful save replaces the file
atomically. Parallel moves follow separate curves. If print reports overlapping
vertex captions, use shorter names or space the vertices farther apart in
`coordinates`. Enlarging the page scales the captions and spacing together.

Printed node links show incoming components and aligned levels. Preview with
`TreeView(tree, mode='tree', compact=True, game=game)`. Local H/T/S sets and
finite leaf assignments use names with external IDs for blank or duplicate
names. A shared row label requires matching levels. Use `aggregate=True` for
counts if centred captions cannot fit.

`occupied=` takes a PM player record or its raw tree and requires tree mode.
Use the unmodified host from `genstree`. Only finite measure leaves supply
vertex captions. The record also checks effective host parameters. Solid paths lead to finite
ranks and dashed paths to unused leaves. The line below the host shows only
nonzero counts of shaved, attracted or unresolved vertices you supply, plus
`No finite ranks` if the finite domain is empty. With nothing to report, the
drawing reserves no space for the line. To include the round's unresolved count, pass
`occupied=dict(even, unresolved=row['unresolved'])`. Attraction adds no ranks.

## Development checks

```sh
python -m pip install meson-python meson ninja pytest build
meson setup build-py -Dpython=enabled -Dlenstree=disabled
meson compile -C build-py
meson test -C build-py test_strahler test_strahler_alloc test_python --print-errorlogs
python -m build --wheel --outdir dist
```

`test_python` runs pytest through Meson. Existing measured slow corpus pairs
are in `test_python_slow`, excluded by the default Meson setup; run explicitly
with `meson test --setup=all ... test_python_slow`. Installed-wheel tests use
`STRAHLER_BUILD_DIR` to find comparison CLIs and leave `STRAHLER_LIB` unset.
C API ownership and failure injection also run in the sanitizer and Valgrind
jobs. The Linux Python test checks RSS across 1,000 repeated call batches.

`search="table"` orders the small `(k,t)` hosts by exact leaf count for the
larger initial player height, then falls back to ratio order. It preserves
the individual height caps and repeats a productive pair during iterative
shaving. [Data and height sensitivity](../HOST-ORDER.md).
`search="monotone-tab"` reads a nested prefix generated offline using the
host embedding bound, then uses ordinary ratio order for every untried
positive-t pair. The inclusion guarantee applies to the prefix.

For a fixed STRPM pair, `k=K, t=T, iter_shave=True, repeat_fixed=True` keeps
the same hosts until shaving completes or stalls. Without `repeat_fixed`,
the fixed PM API retains its single-round behavior.
