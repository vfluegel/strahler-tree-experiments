# MLSolver’s μ-first Nester games

The seven plain games use the built-in `#nester(n)` from MLSolver 1.2’s
`test/defs.txt`. The two copies of F in `F | !F` each have n binders.
The first is μ, followed by ν, alternating inwards. Keiren’s generator uses
the opposite parity of binder at every index. [Keiren series and build recipe](../nester/README.md)

MLSolver defines the macro in its environment file as follows.

```text
#nesterpostfix($n, $i) :=
    \ $n = $i -> q_$i | (<a>(X_$i))
    \ tt -> q_$i | (<a>(X_$i & #nesterpostfix($n, $i + 1)));

#nesterhelper($n, $i) :=
    \ $n < $i -> #nesterpostfix($n, 1)
    \ $i % 2 = 0 -> nu X_$i.#nesterhelper($n, $i + 1)
    \ $i % 2 = 1 -> mu X_$i.#nesterhelper($n, $i + 1);

#nester($n) := #nesterhelper($n, 1) | !#nesterhelper($n, 1);
```

From the repository root, the command for each n is

```bash
ml=.cache/mlsolver/mlsolver
"$ml/bin/mlsolver" -ve -env "$ml/test/defs.txt" --validity lmmc -pg "#nester($n)"
```

The fixture contains exactly stdout compressed with bzip2 level 9.
The manifest records the literal formula for each n, compressed and plain
SHA-256, vertices, edges, priorities, heights and host caps. It also pins
the executable, definitions and MLSolver tarball. The build used OCaml
4.00.1 and tarball SHA-256
`d92cf78567a6b261f5135edd0791f2f8d60b23c2eeade83eb379164f08af2f8b`.
[Plain manifest](plain-manifest.json)

```bash
systemd-run --user --scope -q -p MemoryMax=2G nice -n 19 env OCAMLRUNPARAM=o=40 \
    python3 scripts/gen_nester_mu.py
```

## Recordings

| File | Completed measurements |
|---|---|
| [results-60s.json](results-60s.json) | 59 adaptive attempts across two orders and six methods, plus 203 fixed pairs on n=4,5 |
| [adaptive-3600s.json](adaptive-3600s.json) | 69 adaptive attempts across the same orders and methods |
| [fixed-tmax-3600s.json](fixed-tmax-3600s.json) | 14 timed probes at k=2,3 on n=3…6, 12 earlier solve witnesses and 6 memory preflights |
| [zielonka-serial-600s.json](zielonka-serial-600s.json) | Local and Oink Zielonka on all seven games, one run at a time |

The manifest pins the original local Zielonka bitsets for n=1…3. The four
recordings also cite winner bitsets for the larger games they cover.
Each bitset identifies its compressed input. Local and Oink Zielonka agree
on all seven partitions. [Winner bitsets](references/)

## Reproduce the recordings

From this worktree, launch when two solver slots are available.

```bash
jupyter-examples/nester-mu/run.sh
```

The launcher uses the stamped local canonical-prefix CLIs in
`.cache/cabp/native-new` and the Oink revision used for Keiren’s serial
baseline in `.cache/cabp/oink-old`. Oink uses one Lace worker, verification,
and disabled preprocessing. Each case and reference has a 2 GiB limit.
The optional arguments `baselines`, `minute`, `frontier` and `exclusion`
select individual stages. Results go to `.cache/nester-mu/runs`. Set
`NESTER_MU_OUTPUT_DIR` to choose a fresh directory for a new build or resume a
matching run. The cap sweep reads completed adaptive witnesses from that run.
Set `JOBS=1` for a serial sweep.
[Notebook 08b](../08b-nester-mu.ipynb) reads the completed recordings offline.

The one-minute and one-hour adaptive passes each start at n=1 and stop at
the first unsuccessful case independently for each of the six backends and
two orders. The minute pass also maps n=4,5 with AD-sym, AD-sym+iter,
PM and PM+iter at k=1…6, t=0…6. A measured solve prunes dominated cells
from the search for minima. If plain PM solves adaptively but the map
contains no solve, the runner repeats its fastest solving pair.

The exclusion stage covers n=3…6 and the same four fixed methods at
`2:tmax` and `3:tmax`. The planner checks host memory and cites
fixture-matched solve witnesses from completed minute and hour recordings.
It accounts for earlier shaving rounds when using adaptive witnesses.
Run `jupyter-examples/nester-mu/run.sh plan` for current decisions and
the number of remaining probes. Each exclusion checkpoint pins the
recordings that informed it. Both collection and offline validation check the
PM build stamp for the audited canonical-prefix kernel before accepting PM exclusions.

| Stage | Cases at the full deadline | Balanced two-slot budget |
|---|---|---:|
| Baselines | 7 Oink + 7 local Zielonka, all serial at 600 s | 2 h 20 min |
| Minute | 7 serial references, 84 adaptive cases, up to 336 fixed cells and 2 serial PM follow-ups | 3 h 39 min |
| Frontier | 7 serial references and up to 84 adaptive cases at 1 h | 49 h |
| Exclusion | Up to 4 serial references and 20 measured pairs at 1 h | 14 h |
| **Total** | **Before frontier stops and solve-witness pruning** | **68 h 59 min** |

Of the 32 proposed cap probes, 12 exceeded the 2 GiB host estimate.
Six of those had earlier solve witnesses. The budget assumes fully measured
maps, late frontier stops and full deadlines. Actual elapsed time also includes setup and checkpoint I/O.

For a serial smoke run on n=1…3, use

```bash
systemd-run --user --scope -q -p MemoryMax=2G nice -n 19 jupyter-examples/nester-mu/run.sh smoke
```

Smoke uses 1–2 seconds per case and writes its four recordings under
`.cache/nester-mu/smoke/`.
