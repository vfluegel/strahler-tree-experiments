# Strahler tree experiments

Tools for generating Strahler trees and computing attractor decompositions
and progress measures of parity games, based on
[The Strahler Number of a Parity Game](https://arxiv.org/pdf/2003.08627).

## Build

You need Meson 1.4+, Ninja, a C23 compiler (Clang 18+, GCC 14+, or recent
Apple Clang), and a C++20 compiler. Install Boost to build `lenstree` and
Graphviz to render DOT files. On macOS:

```sh
brew install boost graphviz meson ninja
```

```sh
meson setup build
meson compile -C build
meson test -C build --print-errorlogs
```

The binaries are written to `build/`. Prebuilt binaries for Linux x86_64 and
macOS arm64 are available from [GitHub releases](https://github.com/vfluegel/strahler-tree-experiments/releases).

## Commands

| Command | What it does |
| --- | --- |
| `genstree` | Generate Strahler trees as leaf labels, DOT, or JSON; count or select leaves. |
| `lenstree` | Count leaves or select a leaf using the Boost-based implementation. |
| `pms2dot` | Read progress-measure branches from standard input and draw their prefix tree as DOT or JSON. |
| `pgfilt` | Read a PGSolver game from standard input, check it, and print statistics or normalized text. |
| `pgstrahler` | Print winner counts and exact Strahler numbers for one or more games. |
| `pg2adot` | Compute and verify attractor decompositions; output DOT or JSON. |
| `pg2pmdot` | Compute Strahler or succinct progress measures; output DOT, JSON, or leaf streams. |
| `str-tree` | Check p-level successors in the example tree compiled into the binary. |

Marcin Jurdziński wrote the exact algorithm and the original program.
Use `pgstrahler [FILE...]` for numbers or `pg2adot --algorithm=exact` for
minimum-Strahler decompositions. Neither needs a host. The algorithm takes
exponential time in the worst case.

Run these examples from the repository root. They use a small game from
[tests/games/](tests/games/):

```sh
./build/pgfilt < tests/games/strahler_two.pg
./build/pg2adot --adaptive-t tests/games/strahler_two.pg > decomposition.dot
dot -Tsvg decomposition.dot > decomposition.svg
./build/pg2adot --algorithm=zielonka --format=json tests/games/strahler_two.pg > decomposition.json
./build/pg2pmdot --algorithm=strahler tests/games/strahler_two.pg > measures.dot
./build/pg2pmdot --algorithm=succinct --format=json tests/games/strahler_two.pg > measures.json
```

Both solvers read standard input when the filename is omitted or `-`.
With no host, search or shaving options, the three algorithms below start at
`(k,t)=(1,0)` and remove certified dominions between rounds.

| Algorithm | Default search | Prefix floors |
| --- | --- | --- |
| `pg2pmdot --algorithm=strahler` | `skip-chain-tab` | On |
| `pg2adot --algorithm=lifting` | `skip-chain-scc` | — |
| `pg2adot --algorithm=lifting-sym` | `skip-chain-tab` | — |

To reproduce the original PM ratio queue without shaving or floors, or the
original AD single pass on the full host, use these commands.

```sh
pg2pmdot --algorithm=strahler --no-iter-shave --no-prefix-floors game.pg
pg2adot --algorithm=lifting --no-iter-shave game.pg
pg2adot --algorithm=lifting-sym --no-iter-shave game.pg
```

The escape hatches reproduce the original DOT, leaves and statistics.
JSON and trace headers record the actual arguments and build version.
Omit `--search` for the original PM queue. Explicit `--search=ratio` uses
different parameter caps. Use `--no-prefix-floors` alone to disable local prefix
floors in the default PM search. Full-game passes can still seed known opponent
wins at TOP. With an explicit host, search or shaving option,
select `--iter-shave` and `--prefix-floors` explicitly when wanted.
`--initial-shave=all` removes simple dominions before solving. `--compress`
merges consecutive distinct priorities of the same parity.

To generate a tree, count its leaves, or inspect the compiled example:

```sh
./build/genstree --strahler=2 --height=3 --log-leaves=1 --dot > tree.dot
./build/genstree --strahler=2 --height=3 --log-leaves=1 --json > tree.json
./build/lenstree --strahler=2 --height=3 --log-leaves=1
printf '0,e|1,e|\n' | ./build/pms2dot > prefix.dot
./build/str-tree --index=0 --p-level=3
```

For a batch of games, `scripts/make_trees.py` writes trees, run statistics,
per-tree `.metrics` files, and `summary.csv`. It scans directories recursively
and also creates PNGs when Graphviz is installed:

```sh
python3 scripts/make_trees.py --backends zielonka,lifting-adaptive+iter --out trees tests/games/strahler_two.pg
```

### Skip-chain search with iterative shaving

Use `--search=skip-chain --iter-shave` with Strahler PM, lifting, or symmetric
lifting. Each solver repeats a pair while it removes vertices. When the
first pair `(1,0)` stalls, the same run continues on the residual game at
`(2,1)`. It tries the remaining values through `t_max` at `k=2`, then
starts each row from `k=3` onward at `t=0`.

The skipped pairs all describe the same chain as `(1,0)`. The search is
complete because it still reaches the universal host at the theoretical
bounds, provided the host fits the resource limits. In our heat maps, no
iterative run finished at a skipped pair, and PM with shaving spent about
7,400 passes at `k=1, t>0`.

Use `--search=skip-chain-tab --iter-shave` to follow the same opening with
the [monotone-tab order](HOST-ORDER.md). Once `(1,0)` stalls, the solver keeps
the residual and continues with the next host in the nested prefix. It then
tries the remaining positive-`t` pairs with `k >= 2` in ratio order, up to the
original caps. A productive round repeats its pair in both phases.

In Python, pass `search='skip-chain'` or `search='skip-chain-tab'` with
`iter_shave=True`. The family collector accepts either name in `--orders`
for its `+iter` backends. For `scripts/kt_heatmap.py --backends`, use
`lifting-skip-chain+iter` or `pm-strahler-skip-chain+iter` for the
lexicographic order, and `lifting-skip-chain-tab+iter` or
`pm-strahler-skip-chain-tab+iter` for the table order. Collection and
`--validate` report coverage for the backends you select.

With `--search=skip-chain-scc --iter-shave`, non-symmetric AD lifting can try a
pair based on the residual game's SCC rank at the first chain stall, then resume
the table. The probe is AD-only because it cut Nester-5 from a 900-second
timeout to a 57-second solve, while an empty low probe cost PM a full extra
pass on Keiren games. The heat-map backend is `lifting-skip-chain-scc+iter`.
[Search details](docs/incremental-t.md#scc-rank-probe).

## Python and notebooks

The [Jupyter notebooks](jupyter-examples/README.md) show how to build games,
compare solvers, inspect trees, and step through lifting. Start with
[01-quickstart](jupyter-examples/01-quickstart.ipynb).

Download `strahler-notebooks-<version>.zip` from
[GitHub releases](https://github.com/vfluegel/strahler-tree-experiments/releases)
for the notebooks, Python wheels, and pip/uv installation instructions. Wheels
support Python 3.10+ on Linux x86_64 and macOS Apple silicon (11.0+). They are
also available separately on each release; they are not published to PyPI.
See the [Python README](python/README.md) for the API and installation from a checkout.

## Further reading

- [Example decompositions](DECOMP.md) for every solver backend.
- [Algorithms and metrics](ALGOS.md), including how to read the output trees.
- [SIMD implementations and benchmarks](SIMD.md).
- [Host search orders](HOST-ORDER.md), including `--search=table`.
- [Keiren benchmark metrics](KEIREN.md).
- [Command reference and development guide](docs/developing.md), including tree notation and [releases](docs/developing.md#releases).
- [Research notes](docs/).

## License

[MIT](LICENSE) covers the original CLI, public interface, tree output,
shared modules and tests, with the exception below.

### NOTICE

`src/parameter_queue.h`, `src/pm_lift.c`, `src/pm_solve.c`, `src/pm_internal.h`, `src/strpm.c`, and
`src/sspm.c` derive from [Oink](https://github.com/trolando/oink) and
[Vanessa Flügel's fork](https://github.com/vfluegel/oink), branch `print-pms`
(checkout `51c2640fe650fd18d9331cfe5133cf3605a98c31`; tree printing introduced
in `504081d`). Copyright 2017-2018 Tom van Dijk, Johannes Kepler University Linz.
Ported to C23 and modified for tree output, these files remain Apache-2.0;
see [LICENSE-APACHE-2.0](LICENSE-APACHE-2.0).
