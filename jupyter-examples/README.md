# Offline Jupyter examples

Thirteen notebooks for the public `strahler` Python API. Run each notebook from top
to bottom. Its first cell checks the package and library versions and stops if
they differ. Use this directory as the notebook working directory so its game
and Python helpers are importable. Rendering uses inline ESM/CSS and SVG, with no
CDN, Graphviz, or runtime network access. Installation may need internet access
for Jupyter and the optional Python dependencies.

| Notebook | What it covers |
| --- | --- |
| [01-quickstart](01-quickstart.ipynb) | Every backend, linked game/tree views, metrics |
| [02-build-a-game](02-build-a-game.ipynb) | Edit PGSolver text, solve again, inspect changed trees |
| [03-otj22-mcnaughton-zielonka](03-otj22-mcnaughton-zielonka.ipynb) | Figure 1, Hₖ, both recursive algorithms, call trees, live k=2…16 counts |
| [04-step-through-lifting](04-step-through-lifting.ipynb) | Strahler/adaptive hosts, +iter, lifts/rounds/phases, partial candidates |
| [05-compare-backends](05-compare-backends.ipynb) | +pre/+iter metrics, generated and progress-measure prefix trees |
| [06-check-your-own-tree](06-check-your-own-tree.ipynb) | Handwritten trees, violation outlines, repair |
| [07-symmetric-lifting-kary-nester](07-symmetric-lifting-kary-nester.ipynb) | Binary/ternary lifting event counts, bounded Nester runs and historical parameters |
| [08-lexicographic-adaptive-nester](08-lexicographic-adaptive-nester.ipynb) | Keiren’s ν-first Nester games, host trees, one-hour search frontiers, fixed-pair maps, lower bounds on `k` and serial Zielonka timings |
| [08b-nester-mu](08b-nester-mu.ipynb) | MLSolver’s μ-first Nester games, host caps, table orders, fixed maps, one-hour exclusions and Zielonka |
| [09-adaptive-cabp-swp](09-adaptive-cabp-swp.ipynb) | Ten-minute CABP searches on branching (data 2, 4) and strong bisimulation (2, 4, 5, 6, 8), the bounded STRPM fix, and serial Zielonka timings |
| [10-adaptive-ladder](10-adaptive-ladder.ipynb) | Nine ordinary ladder sizes, search orders, endpoint fixed maps and a small live STRPM check |
| [11-adaptive-recursiveladder](11-adaptive-recursiveladder.ipynb) | Recursive ladders n=2…300, growing priority depth, search orders and fixed AD/STRPM maps |
| [12-kt-heatmap](12-kt-heatmap.ipynb) | Universal AD caps and search endpoints on Keiren v1 and SYNTCOMP v2026, AD-minus-PM maps, the effect of shaving, and how AD-sym and the SCC probe compare with AD skip-chain-tab |

Metrics tables use `dominion` for the number of vertices covered by a player's
attractor decomposition (its tree), as in OTJ22 and Jurdziński–Morvan.
`won` counts every certified
win, including preprocessing (`+pre`), earlier shaving rounds (`+iter`), and their
attractors, once per vertex. `unresolved` counts vertices neither player's search
certified. Tree metrics cover only the reported dominion. Tables with these
columns print their definitions; `notebook_support.won_vertices(result, player)`
combines all wins.
Notebook 07 labels Strahler numbers as tree metrics; progress-measure rows
describe occupied measure trees, and AD rows describe dominion decompositions.
The one-minute table and fixed-pair sweeps in notebooks 08, 10 and 11 request
SIMD for canonical-prefix STRPM. Their older lexicographic and ratio runs used
different builds. Notebook 09 uses the corrected build across all four adaptive
orders, with 600 seconds per case.
Nester allows ten minutes per [lexicographic](nester/lexicographic-results-simd-600s.json)
or [ratio](nester/ratio-results-600s.json) case. The one-hour AD comparison
covers plain Nester-6 at (4,3) and at k=3 for t=4…10. The compact Nester-7 and Nester-8 fixtures have fixed-pair measurements and local Zielonka references.
[Nester recordings and compact fixtures](nester/README.md)
After its precomputed prefix, `monotone-tab` uses `table`'s positive-`t` ratio fallback.

MLSolver’s μ-first Nester series has two adaptive sweeps, a fixed-host
exclusion sweep and a serial Zielonka comparison.
[One-minute orders and maps](nester-mu/results-60s.json) ·
[One-hour orders](nester-mu/adaptive-3600s.json) ·
[Fixed hosts at the cap](nester-mu/fixed-tmax-3600s.json) ·
[Serial Zielonka](nester-mu/zielonka-serial-600s.json)

CABP keeps branching and strong bisimulation as separate series. Ordinary
ladders cover every published rung count from 100 to 50,000; recursive ladders
grow through n=300. The notebooks read bundled measurements and winner
references without rerunning sweeps.

From the repository root, prepare the release CLIs once in the checkout venv.
The builder uses fresh source snapshots, stamps each executable with its
SHA-256, source commit and applied patch hash, and runs Ninja with one job
inside a 3 GiB systemd scope.

```sh
python scripts/build_family_tools.py local --revision 4936190
```

To collect a new comparison:

```sh
python jupyter-examples/family_benchmarks.py run --family recursiveladder \
  --build-dir .cache/family-tools/local --orders table monotone-tab --seconds 60 --memory-gib 2 --jobs 2 \
  --output jupyter-examples/recursiveladder/new-results-60s.json
```

The other family names are `nester`, [`nester-mu`](nester-mu/README.md), `cabp` and `ladder`. Recordings preserve
the executable hashes, limits and end-to-end times. Fixture origins and
conversion details are in [cabp/README.md](cabp/README.md),
[ladder/README.md](ladder/README.md) and
[recursiveladder/README.md](recursiveladder/README.md).

Use `--games` for manifest IDs, `--backends` for methods, and `--no-fixed`
for adaptive measurements alone. Each order, backend and series starts at
its smallest selected game and stops at its first incomplete or limited case.
Repeating a command with the same output resumes the recording. Collectors
sharing an output wait on its sibling `.lock` file and validate the latest
checkpoint before starting work. On Ctrl-C or SIGTERM, the collector reaps
active workers before unlocking and leaves interrupted cases pending.

The fixed-pair example uses the audited native revision built above. Use a fresh
output path for a new build. Resume an existing recording with its original
build and settings.

```sh
python jupyter-examples/family_benchmarks.py run --family nester --pairs-only \
  --build-dir .cache/family-tools/local --games Nester-3 Nester-4 Nester-5 Nester-6 \
  --backends AD-sym AD-sym+iter PM PM+iter \
  --pairs 2:tmax 3:tmax --seconds 3600 --memory-gib 2 --jobs 2 \
  --output jupyter-examples/nester/new-fixed-tmax-3600s.json
```

`K:T` accepts an integer budget or `tmax`, the game's manifest
`t_max = floor(log2 N)`. At fixed k and height, a certificate transfers to
every larger t. Every occupied certificate tree has at most N leaves, so
the host at `tmax` already suffices for any certificate at that k.
A verified partial result there rules out completion at that k for every t
with the same backend and shaving policy. Both canonical STRPM and AD obey
this bound. With `+iter`, it applies to the sequence of certificates exposed
by repeating the fixed pair until shaving stalls. Fixed iterative rows save
the number of vertices won in each round. A partial must end in zero and
the round counts must sum to the verified wins. A time, memory or output
limit leaves the question open. [Host monotonicity](../docs/host-monotonicity.md)

The runner prints the resolved pairs and a lower bound in bytes before
launch. Add `--plan-only` for the table alone. The bound counts node and
position arrays for both AD hosts and their simultaneously live symmetric
solver copies, or the first player's STRPM bit and level arrays. Graphs,
temporary trees, and verification need additional space.
`--memory-gib` sets the per-process limit (default 2 GiB).

At `tmax`, a solve at the same or a smaller k under the same backend and
shaving policy gives a **dominated by recorded solve** row with the source
file, SHA-256 and row index. Iterative adaptive evidence must cover the hosts
used in earlier rounds too. PM witness reuse requires a recognized canonical-prefix kernel in both builds. `memory (preflight)` records a lower bound above
the cap. A case that meets both conditions records the solve citation and
the memory finding.

With the audited canonical-prefix build and 2 GiB, the Nester plan leaves 15 of 32 cases to measure.
Both Nester-5 AD-sym variants at `2:15` require at least 2.66 GiB.

| Game | tmax | Backends at k=2 | Backends at k=3 |
|---|---:|---|---|
| Nester-3 | 11 | PM, PM+iter | PM |
| Nester-4 | 13 | AD-sym, PM, PM+iter | PM |
| Nester-5 | 15 | PM, PM+iter | PM, PM+iter |
| Nester-6 | 17 | PM, PM+iter | PM, PM+iter |

## Zielonka baselines

Before building Oink, clone Oink and Lace under `.cache/simd-oink/`, or pass
`--oink-cache` with the directory containing both repositories. The builder
records the Oink and Lace commits.

```sh
python scripts/build_family_tools.py oink
```

`--backends zielonka@oink zielonka --jobs 1` times each baseline once per game.
Selecting either baseline forces one job for the whole recording, including
references, and saves the policy in `baseline_concurrency`.
`--oink PATH` defaults to `.cache/simd-oink/build-zlk/oink`. The collector
checks build stamps, pins executables under `.cache/family-benchmarks/bin/<sha256>/`, and checks their CLI
options before collecting references. Every case runs the worker and its local
imports from `.cache/family-benchmarks/workers/<worker_bundle_sha256>/`.
References and solvers read the manifest-verified fixture copies listed in
`pinned_fixtures`, with paths relative to `.cache/family-benchmarks/`.
Oink runs parallel Zielonka with one
worker, preprocessing disabled, strategy verification enabled, and
`--lace-deque 1000000` tasks by default. Deque exhaustion records
`oink stack`. An allocation failure records `memory`. Both are inconclusive.

A solved Oink reference checks original-ID winner digests against the cited
bundled recording. Its timed run also supplies the Oink baseline row.
Local Zielonka writes verified winner-only JSON and checks its winners
against Oink's bitsets whenever Oink completes. With no available Oink
result the local row records native verification alone.
`seconds` covers the worker end to end and `native_cli_seconds` covers
the executable. `local_solve_seconds` covers the decomposition call before
verification and output. `oink_solve_seconds` and `oink_total_solve_seconds`
come from Oink's log.
Validate any of these recordings with
`python jupyter-examples/family_benchmarks.py check --family FAMILY --output FILE`.

## Release zip

From this directory in an extracted release containing `wheels/`:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m jupyterlab .
```

The zip bundles the Linux x86_64 (glibc 2.28+) and macOS arm64 (11.0+) wheels;
its `requirements.txt` pins the matching `strahler` wheel through
`--find-links ./wheels`. You need Python 3.10+. The zip is
self-contained for the game, generator, helpers, and frontend assets. JupyterLab,
anywidget, and their dependencies must already be installed or available from
a local wheel cache for a fully offline installation. Launching installed
notebooks and using the views requires no network.
The zip also includes the full `keiren/results.csv` and `KEIREN.md` column
definitions. Notebook 07 reads the repository CSV in a checkout, the bundled
copy in a release, or announces a Nester-only fallback if both are absent.
The host-order analysis and its data are copied into the zip; notebook links
are adjusted for that layout when packaging.

For Colab or a single machine, each wheel is also attached to the release, e.g.
`%pip install https://github.com/vfluegel/strahler-tree-experiments/releases/download/v<version>/strahler-<version>-py3-none-manylinux_2_28_x86_64.whl`.

## Checkout (venv/pip)

From the repository root, with the C23/C++20 toolchain described in
[the package README](../python/README.md):

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install meson-python meson ninja
python -m pip install --no-build-isolation -e '.[notebooks]' \
  --config-settings=build-dir="$PWD/build-editable" \
  --config-settings=setup-args=--buildtype=debug \
  --config-settings=compile-args=-j2
python -m pip install -r jupyter-examples/requirements-dev.txt
cd jupyter-examples
python -m jupyterlab .
```

Editable imports can rebuild native code; keep this venv activated so Meson is
available. `STRAHLER_LIB` may select an existing development build instead of the
library beside the package, but its version must match package metadata.

After changing a notebook or the library, run `python scripts/execute_notebooks.py`
from the repository root in that venv. It saves executed outputs for GitHub,
including static game and tree views, and removes widget state and timing data.
Rerun the cells in Jupyter to use the interactive controls.

## Checkout (uv)

```sh
uv venv .venv --python 3.10
. .venv/bin/activate
uv pip install meson-python meson ninja
uv pip install --no-build-isolation -e '.[notebooks]' \
  --config-settings=build-dir="$PWD/build-editable" \
  --config-settings=setup-args=--buildtype=debug \
  --config-settings=compile-args=-j2
uv pip install -r jupyter-examples/requirements-dev.txt
cd jupyter-examples
python -m jupyterlab .
```

## Widget API

```python
from strahler import Game, trace
from strahler.widgets import GameView, TreeView, Stepper

game = Game.from_file('otj22-fig1.gm')
view = GameView(game)  # deterministic priority layers
view.highlight([0, 1], colour='#bbf7d0', name='target')
stepper = Stepper(trace(game, 'zielonka-sym'))
stepper.next('check')
print(stepper.verify(stepper.state.event['player']))
display(view, stepper, stepper.call_tree())
```

- `GameView.show_check(verdict, player)` and `TreeView.show_check(verdict, player)`
  outline located violations: blue for Even, brown for Odd, with condition/node
  titles and witness edges. Successful checks clear that player’s layer.
- `GameView(game, coordinates={id: (x, y), ...})` scales caller coordinates.
  Squares are Even, regular pentagons Odd; labels show priority and name. `selected` is
  the clicked external ID. Named highlight layers are replaced independently.
  IDs above JavaScript's exact integer range (2⁵³−1) are rejected; renumber them
  before displaying the game.
- `TreeView(tree, game_view=view)` accepts a Node, H/T/S dictionary,
  JSON text, `genstree` document, or a PR #31 prefix tree. Set `tree` to update;
  switch `mode` between `squares` and `tree`. Decompositions with at most 40
  vertices and depth at most 4 (root depth 0) start in squares; others use a tree.
  Squares have a full-height S column on the right, H above T on the left, and
  ordered children below. Empty regions stay visible. Pass `game_view` or
  `game=game` for shapes, priorities, and game edges; otherwise vertices show IDs.
  Light grey edges run behind vertices. `edges=False` hides them; more than 200
  edges among displayed vertices suppresses all arrows. Hover highlights the
  node's vertices. `view.link(other)` shares hover and selection between two
  TreeViews of the same tree. `boxes` is a deprecated alias for one release.
  `None` and documents with `tree: null` display an empty placeholder.
- `view.save("figure.pdf", width_mm=122, min_pt=7)` exports a game or tree.
  Set `font_family="Nimbus Roman"` to change the print font or
  `owner_legend=False` to omit the owner key. PDF needs CairoSVG.
  `compact=True` previews printed node links. `occupied=player_record`
  highlights finite paths on a `genstree` host and locks tree mode. See
  [print export](../python/README.md#print-export).
- `Stepper(run)` exposes `state`, `index`, `badges`, `game_view`, `tree_views`,
  `seek(i)`, `step()`, `back()`, `next(kind)`, `end()`, and `verify(player)`.
  `call_tree()` creates a linked call tree. The slider sends on release, not
  during dragging. State and checkpoints are computed lazily; the default
  interval caches about 128 prefixes for large recordings. Timeline ticks are
  sampled to at most 1,000. No full trace is sent to the frontend.
  Tree views follow the same size/depth rule as the algorithm runs, until you
  choose a mode explicitly.

Collection is synchronous, and the trace's event limit still applies. Exceeding
the limit raises an exception and does not return a solved game. `end()` jumps
to the end of the recording. Badges show the algorithm's latest recorded check
with its step and original subgame. They also show a separate, fresh `check()`
verdict on the current candidate, including its `Condition` name (for example,
`PRIORITY`). Failed Definition 1 checks display "decomposition candidate"; this
does not independently certify Definition 3. Lifting candidates pass through
`materialize_partial`; structural diagnostics remain visible beside verdicts.

The paper notebook cites [Thejaswini, Ohlmann, and Jurdziński, FSTTCS 2022](https://doi.org/10.4230/LIPIcs.FSTTCS.2022.44).
Its handwritten Figure 1 tree includes the empty ε₁₁ child; solver trees prune
it. The generator is copied from the checked repository fixture. Its streaming
call counter uses the documented C ABI, retaining no event list, and frees all
native handles even on error. It reuses the package's ABI-checked loader and C
signatures through `strahler._native`. The notebook recomputes and asserts all
k=2…16 counts. `zielonka-sym` follows the corrected entry invariant and trap
closure documented in `docs/symmetric.md`; the notebook and widget identify
that difference from printed pseudocode. Pseudocode highlighting maps recorded
events to abbreviated semantic blocks; it does not identify exact C lines.

## Tests

With the checkout venv activated and package installed, select the registered
Meson tests (use the same build for all checks):

```sh
python -m playwright install --only-shell chromium
meson test -C build-editable \
  test_widgets test_widgets_browser test_notebooks --print-errorlogs
```

Or use an existing debug library:

```sh
STRAHLER_LIB="$PWD/build" \
PYTHONPATH=python python -m pytest tests/test_widget_state.py \
  tests/test_widgets.py tests/test_widgets_js.py tests/test_widgets_browser.py \
  tests/test_notebooks.py -q -s
```

`nbclient` starts the kernel from the test interpreter, executes every notebook,
prints each runtime, and rejects error outputs, including those captured in
Output widgets. Saved notebooks have outputs and execution counts, static
fallbacks for widgets, and no saved widget state. A version check reminds you to
rerun them after a release bump. The execution test runs a copy. Node
checks inline ESM syntax when available locally and is required for that check
in CI. The package CI runs the same tests on Linux and macOS. Browser rendering
and pointer/keyboard interactions are tested with Playwright's Chromium headless
shell in the Linux package job, with a cached browser installation. The browser
tests load inline ESM using a small anywidget model stub, round-trip changes to
Python, and reject console errors, exceptions, and attempted network requests.
They skip only when Playwright cannot be imported; missing browsers and launch
failures fail the tests. Browser installation is a development step and may
require network access; notebook use never downloads a browser.
