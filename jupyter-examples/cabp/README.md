# CABP_SWP inputs

These are two parameter values of Keiren's protocol equivalence-checking family:
data size 2 and 4, with capacity and window size both fixed at 1. Branching
bisimulation and strong bisimulation are separate series. The branching
simulation selection is byte-identical to branching bisimulation, so we do not
count it as another instance.

The data-size-2 branching game is the existing `examples/cabp_swp.ehoa.pg`.
A symlink reuses it in a checkout; the notebooks release zip includes its
contents. Converting the pinned SYNTCOMP eHOA file with `knor --print-game`
reproduces it byte for byte.

The [SYNTCOMP v2026 repository corpus](https://github.com/SYNTCOMP/benchmarks/tree/4105caf1f1e5fd3b76657879bfce8021d130cbde/parity/keiren)
also supplies both strong-bisimulation inputs as related comparison cases.
Only the branching data-size-2 anchor appears in the original 484-game release
selection, as confirmed by the pinned
[release receipt](https://github.com/SYNTCOMP/benchmarks/blob/f3374c9cab0d829498b4c055ed00ac2375e88e67/selection/releases/syntcomp26v2/parity-v2026.csv). Its
[readme](https://github.com/SYNTCOMP/benchmarks/blob/4105caf1f1e5fd3b76657879bfce8021d130cbde/parity/keiren/readme.md)
explains the 50 MB selection cutoff. The larger branching game was recovered
from [Keiren's CC0 archive](https://doi.org/10.6084/m9.figshare.6004130.v1)
and passed through the same pinned `pg2hoa.py` and Knor conversion. Its eHOA
file is about 130 MB, beyond that selection cutoff. It is a reconstruction,
rather than a file shipped in SYNTCOMP 2026.

`manifest.json` pins source members, conversion tools, input/output checksums,
graph sizes and host bounds. The measured games retain Knor's split-vertex
representation throughout; the original Keiren graphs have different sizes.
Priorities `{0,3,4}` normalize to `{0,1,2}`. This gives AD heights 2/2 and
STRPM heights 2/3, counting the root.

Check the bundled files without a network connection:

```sh
python scripts/gen_notebook_families.py --family cabp --check
```

To recover missing files, omit `--check` and supply `--knor /path/to/knor`.
The script fetches pinned sources and rejects different converted output.

Recorded experiments use **60 seconds and 2 GiB per process**, at most two
solvers together, and no additional AD leaf limit. Independent Zielonka
references have their own identical limits. Times cover input decompression,
native parsing/solving/verification, JSON writing and streaming reduction,
and winner checks. `native_cli_seconds` isolates the native command, including
its JSON output; it is still not a kernel-only timing. The reference time is
separate. `stage` identifies where an observed deadline occurred.

Every returned certificate is checked by the solver. Where the reference
finished, compact winner bitsets also check partial containment and complete
equality on the original game. A reference limit is recorded independently.
Timeouts leave host sufficiency unknown. A series frontier stops only further
adaptive measurements of that method/order/relation; it makes no claim about
the solvability of larger instances. Fixed maps cover the two data-size-2
anchors, every admissible k, and t=0…3. Unmeasured dominated cells are skipped
only because they cannot be new coordinatewise Pareto minima.

Two separately labelled plain-PM follow-ups repeat the fastest successful
adaptive pairs after the declared fixed grid: branching `(3,7)` and strong
`(3,5)`. Both solve; unmeasured predecessors mean these are sufficient pairs,
not confirmed minima. The collector reproduces this follow-up policy.

The adaptive CABP pass overlapped the last Nester jobs on the shared four-CPU
host. Fixed maps, follow-ups and the ladder pass followed afterwards. The
recording preserves that workload note and the measured worker/executable hashes.
New runs store references atomically by content hash, so a shorter-budget
recording cannot overwrite or delete a published reference. A separate 2 GiB
file-size cap applies to temporary reports; reaching it is an output limit.

## Ten-minute comparison

All four shipped games already have a verified solve below t=8. The open
threshold is for plain PM on branching/data=4. Run from the CABP worktree root
when two solver slots are available. The default launch (`all`) runs the six stages
in order, at **600 seconds and 2 GiB per
case, fixed probe or reference**. Notebook 09 displays the native results.

```bash
bash jupyter-examples/cabp/run-600s.sh
```

| Stage (also a launcher argument) | Work | Balanced two-slot budget |
|---|---|---:|
| `decisive` | 12 fixed probes on strong/data=5,6,8 in three recordings, each with 3 serial references | 2 h 40 min including odd probes |
| `target` | 3 HEAD branching/data=4 plain-PM probes, plus 1 serial reference | 30 min including the odd probe |
| `oink` | 4 games × 2 revisions × 2 solvers | 1 h 20 min |
| `compare` | 8 PM/PM+iter comparisons, up to 8 new probes, 48 old probes and 16 references | 6 h |
| `adaptive` | 4 games × 6 backends × 4 orders, plus 4 serial references | 8 h 40 min |
| `generated` | Strong/data=5,6,8 adaptive frontier, Oink and serial Zielonka | 8 h 30 min |

The default totals **27 h 40 min of balanced-slot budget**. Allow **10 min
for scan imbalance**, plus startup, hashing, checkpoints and cleanup. These are elapsed-time budgets for
sequential stages. Actual runs stop when the solver returns. Use `preflight`
for just the build and fixture checks. Each stage can also run individually.

```bash
launch=jupyter-examples/cabp/run-600s.sh
bash "$launch" decisive
bash "$launch" target
bash "$launch" oink
bash "$launch" compare
bash "$launch" adaptive
bash "$launch" generated
```

The shipped `adaptive` stage measures lexicographic, ratio, table and monotone-tab on each game.
The batches group by data size so a size-2 limit cannot skip size 4.
The threshold stage measures HEAD plain PM at **(1,0), (2,7), (3,7)**.
At k=1 all budgets give the same chain. At k=2,3 a verified partial at 7
rules out all smaller t for that k on the corrected build. Three verified
partials rule out a sub-8 plain-PM solve on this game. A solve provides a
witness and a limit leaves the corresponding k open. PM+iter already has
a verified sub-8 strategy on branching/data=4 in the canonical recording.

For the lift comparison, the following are HEAD fixed probes. Historical
and adaptive pairs provide starting points. Only a verified fixed solve at
(k,U) enables an old scan for that same game, method, k and shaving policy.

| Game | Plain PM | PM+iter |
|---|---|---|
| Branching/data=2 | (3,5) | (2,1) |
| Strong/data=2 and strong/data=4 | (2,5) | (2,1) |
| Branching/data=4 | Reuse the smallest solving t from the threshold stage | (3,1) |

If the three branching/data=4 probes yield no witness, try one distinct
plain-PM endpoint from the 600 s adaptive recording (smallest t first), or
(3,21) if none is available. If this also fails to solve, report the comparison
open. A standalone `compare` uses a completed matching threshold recording
when available and otherwise runs its own fixed HEAD probe.

Scan old budgets 0 through U in order, stopping at an old solve. Verified
partials at **every** old budget through U prove a strict decrease. A limit
leaves a gap. An old solve at or below U establishes an old witness, while
HEAD could still solve lower. Each comparison saves the probe rows and the
summary links them in `comparison-600s.json`. The two independent slot
queues include a fresh reference with each new or old recording. Their
maximum job lengths in launch order are 25, 9, 9, 9, 5, 5, 5 and 5 ten-minute
units. The longest possible two-slot schedule in that order is 37 units.
The bound of 48 old probes is 22 + 3 × 6 + 4 × 2.

### Generated strong-bisimulation stage

`decisive` runs the following pairs on each of strong/data=5,6,8. Each
recording saves the fixed rows, build and worker hashes, limits and reference
checks. AD-sym solved all three at (1,0), giving a sub-8 witness on all seven
fixtures together with the shipped results. On each generated size, corrected
PM+iter solved at (2,1) and pre-fix PM+iter returned verified partials at
both (2,0) and (2,1). This proves a strict decrease at k=2 on all three.

| Fixed recording | Build | Pairs per game | Budget including serial references |
|---|---|---|---:|
| [AD-sym fixed rows](decisive-ad-sym-600s.json) | HEAD | AD-sym (1,0) | 50 min |
| [Corrected PM+iter fixed rows](decisive-pm-iter-new-600s.json) | HEAD | PM+iter (2,1) | 50 min |
| [Pre-fix PM+iter fixed rows](decisive-pm-iter-old-600s.json) | Pre-fix | PM+iter (2,0), (2,1) | 1 h |

During `all`, the generated adaptive frontier reads the shipped strong rows
from `adaptive-data2-600s.json` and `adaptive-data4-600s.json`. Each backend
and order advances to size 5 only if it solved both anchors, then proceeds
through sizes 6 and 8 until its first partial or limit. The generated recording
cites the source files by SHA-256. Reading or resuming it checks those files.
The Oink and Zielonka baselines cover all three new games independently.

A standalone `generated` uses whichever shipped anchor recordings are
complete. With neither present, its frontier starts at data=5. The filename
identifies the starting conditions, for example
`generated-adaptive-after-2-4-600s.json` or `generated-adaptive-from-5-600s.json`.
All anchor measurements stay in the shipped recordings.

| Generated work | Cases at 600 s each | Balanced elapsed budget |
|---|---|---:|
| Adaptive | Up to 3 sizes × 6 backends × 4 orders, plus 3 serial references | 6 h 30 min |
| Oink | 3 games × old/new × strpm/strpm-simd | 1 h |
| Serial Zielonka | 3 one-worker runs of zielonka@oink on new Oink, then 3 local runs on HEAD | 1 h |

The generated manifest pins the compressed games, host bounds and winner
bitsets. The bitsets in `references/` come from the generator pilot's verified
per-vertex Zielonka reports. The collector checks fresh references against
them and uses them for winner checks if a fresh reference hits a limit.
Native recordings use the `decisive-*-600s.json` and `generated-*-600s.json` filenames in this directory.
The Oink STRPM records use the game IDs in `.cache/cabp/oink-{old,new}-600s/`.
See the [generated manifest](generated/manifest.json).

The collector validates completed shipped checkpoints against the original
worker provenance and requested run settings. For an interrupted shipped run,
it verifies the original bundle in `.cache/family-benchmarks/workers/` and
uses that worker for the remaining measurements. If the bundle is missing,
the collector restores it from local Git revision `186d25a`.

### Optional full minimum-t matrix

```bash
bash jupyter-examples/cabp/run-600s.sh min-t
```

This runs `family_benchmarks.py`'s `--min-t` policy on HEAD and the pre-fix
build in separate recordings. On HEAD, AD-sym and AD-sym+iter use k=1,2.
Both builds run PM and PM+iter
use k=1,2,3 with Even clamped to 2. In manifest order the t caps are 19, 16,
21 and 18. At fixed k the corrected methods start at 7, then bisect.
A resource limit leaves both sides eligible. With no upper witness the next
larger untested budget gets priority. The old PM methods scan upward from 0
because a partial need not transfer to smaller budgets on that executable.
An unrecognized PM build also uses the upward scan.
[Host monotonicity](../../docs/host-monotonicity.md)

Every probe is a fixed row. The memory-only preflight records an oversized
host as inconclusive without starting the solver. For example, branching/data=4
AD-sym at (2,21) needs at least 2.125 GiB. Measured memory, timeout and report
limits also leave the budget open. `min_t_bounds` records the inclusive lower
bound and the smallest witnessed solve, or null if none was observed.
`exact` means the bounds meet, `interval` leaves a gap, and `none` rules out
the manifest range. The checker replays the probes on resume.

Without inconclusive probes the balanced bounds, including four serial
references per build, are **17 h 20 min** for HEAD (≤200 probes) and
**39 h 40 min** for old (≤468). With censoring, HEAD has at most
780 distinct cells, or **65 h 40 min** balanced. The old scan keeps its
468-cell bound. Allow up to **1 h 50 min
of scheduling slack per build** for a serial 22-probe tail, plus overhead.

### Builds and smoke results

The native lift changed in `1a95af9`. Its parent `3f7b033` already supports
fixed iterative shaving. `639010d` changed adaptive host ordering and
`0225dab` remeasured the corrected kernel. The fixed-host comparison uses
`3f7b033` and HEAD `4936190`. For Oink, `85230b6` is the direct parent of
`f46e4b0`. Both use Lace `56d1c65` and the same repository benchmark patch
for allocation reporting and the Lace deque option. Both native builds use
the same AD-only diagnostic patch so allocation failures in the leaf stream,
parser, symmetric host copies, labels, positions and certificate verifiers
reach the collector. These probes leave the host budget inconclusive. A rejected
certificate stops the run even if the CLI also reports an allocation failure.
Preflight checks all six executable digests and
their expected source, patch and (for Oink) Lace commits before the first
batch. Only an audited native commit and patch combination enables PM bisection.
The commands below reproduce the stamped builds in this worktree.

```bash
cache=.cache/cabp
upstream="$cache/upstream"
mkdir -p "$upstream"
test -d "$upstream/oink/.git" || git clone --no-checkout https://github.com/vfluegel/oink "$upstream/oink"
test -d "$upstream/lace/.git" || git clone --no-checkout https://github.com/trolando/lace "$upstream/lace"
python3 scripts/build_family_tools.py local --host-diagnostics --revision 3f7b033 --destination "$cache/native-old"
python3 scripts/build_family_tools.py local --host-diagnostics --revision 4936190 --destination "$cache/native-new"
python3 scripts/build_family_tools.py oink --revision 85230b6 --lace-revision 56d1c65 --oink-cache "$upstream" --destination "$cache/oink-old"
python3 scripts/build_family_tools.py oink --revision f46e4b0 --lace-revision 56d1c65 --oink-cache "$upstream" --destination "$cache/oink-new"
```

The native collector needs `ijson`. This worktree has a local copy for the
system Python in `.cache/cabp/pylib`. The launcher selects it. Each build
uses an independent local clone and one Ninja job under `MemoryMax=3G`.
The executable's `.provenance.json` records its digest, source and patch.

In the round-one recordings, before the diagnostic patch, 80 old and 46 new
fixed probes on **strong bisimulation, data=2** (125,084 vertices) finished
within 12 seconds each with one worker. All checked against the Zielonka
winners. Entries below are least t, old → new.

| Backend | k=1 | k=2 | k=3 |
|---|---|---|---|
| AD-sym and AD-sym+iter | 0 → 0 | 0 → 0 | outside cap |
| PM | none through 16 on either | 5 → 5 | 5 → 5 |
| PM+iter | none through 16 on either | 2 → 1 | 2 → 1 |

All 24 round-one HEAD adaptive smoke cases also verified on that same game.

| Final pair | Lexicographic | Ratio | Table | Monotone-tab |
|---|---|---|---|---|
| All four AD methods | (1,0) | (1,1) | (1,0) | (1,0) |
| PM | (2,5) | (3,5) | (2,5) | (3,5) |
| PM+iter | (2,1) | (2,1) | (3,1) | (3,1) |

In the round-one smoke, Oink scalar and SIMD both stopped at `(2,1)` on
both builds, within 0.53 s end to end. All four strategies verified. Both solvers seed a ratio queue at
`(1,1)` and retain wins across pairs (`ALWAYS_RESET=0`). Neither parses a
fixed pair or starting pair. Release builds print `Solved with k = K, t = T`
without a per-vertex trace. `-v` verifies the strategy. The launcher disables
single-parity, self-loop and winner-controlled-cycle shortcuts individually,
retaining priority renumbering to match the normalized native inputs. An
exhausted SIMD search hands its residual to tangle learning after t=7. On
these normalized games Oink searches through k=2 and native PM can request k=3. Oink pairs are adaptive endpoints. A verified SIMD fallback
records a null pair. Scalar exit 255 with only the verifier diagnostic
`not every vertex is won` and no endpoint records `search exhausted` with
a null pair. Other verifier failures are errors. Both harnesses use the same nominal wall and address-space
caps. Oink elapsed time includes input, solving and strategy verification.
Native elapsed time also includes writing and reducing JSON under a 2 GiB
file-size cap, and checking winners when the independent reference succeeded.
Use the wall times as end-to-end measurements of each pipeline.

Each Oink attempt atomically replaces one JSON file containing its manifest
fixture hash, pinned command, executable and source provenance, limits, elapsed
time, peak RSS, exit status, watchdog expiry, outcome, final pair and logs in
`.cache/cabp/oink-{old,new}-600s/`. Restarting reuses finished non-error records
with matching inputs, executable, command and limits after rechecking the logs.
SIGINT and SIGTERM stop scheduling cases and reap active solvers. The round-one native smoke JSON and four
Oink smoke logs are in `.cache/cabp/smoke-*`. A fresh HEAD SIMD run on
strong/data=2 verified `(2,1)` in 0.45 s under the 12 s smoke deadline.
Its self-contained record is in `.cache/cabp/oink-new-12s/`.
[Oink scalar search](https://github.com/vfluegel/oink/blob/f46e4b0621434b3ab8042831038ca6d941f03473/src/solvers/strpm.cpp)
[Oink SIMD search](https://github.com/vfluegel/oink/blob/f46e4b0621434b3ab8042831038ca6d941f03473/src/solvers/strpm_simd.cpp)

Each shipped game has a verified strategy using t below 8. The strong games
have AD chain solves. Branching data=2 has a fixed PM witness at `(3,5)` and
branching data=4 solved in 15 PM+iter rounds using the monotone prefix
`(1,0), (3,1)`. A method-specific threshold can still be higher. In particular,
the plain-PM threshold for branching data=4 remains open. On branching
data=2 the previous fixed PM witnesses `(3,7)` and `(3,5)` establish upper
bounds for their respective builds. [Historical recording](results-60s.json)
[Canonical-prefix recording](table-orders-canonical-60s.json)

### Larger CABP_SWP games

Keep `capacity=1`. The templates use capacity only in the separate Buffer
process. For CABP/SWP the effective controls are the alphabet `datasize` and
SWP's `windowsize`. First increase data size at window 1, starting with
strong bisimulation. Increasing the window also grows the sender and receiver
data lists, occupancy bits and sequence-number range. Try `(data,capacity,window)
= (2,1,2)` separately after measuring the first ladder. There is no calibrated
vertex estimate for window 2. [Keiren's case definitions](https://github.com/jkeiren/paritygame-generator/blob/c3579ea8c2e04f569efeaf96a07108b166fe2ffe/cases/equivchecking/__init__.py)
[SWP template](https://github.com/jkeiren/paritygame-generator/blob/c3579ea8c2e04f569efeaf96a07108b166fe2ffe/cases/equivchecking/specs/mcrl2/swp_lists.mcrl2)

| Data at capacity/window 1 | Strong vertices | Branching vertices |
|---:|---:|---:|
| 2, measured | 125,084 | 875,281 |
| 4, measured | 339,444 | 2,512,705 |
| 5, projected | 0.47 M | 3.53 M |
| 6, projected | 0.61 M | 4.66 M |
| 8, projected | 0.92 M | 7.21 M |

These are Knor split-game sizes, extrapolated separately by relation as
`N(4) × (d/4)^log2(N(4)/N(2))`. Two points give a planning estimate only.
At data 4 the successful branching PM+iter run used 679 MiB peak RSS.
The original solver-memory projection gave about 0.93, 1.23 and 1.90 GiB at data 5, 6 and 8.
Strong data 4 peaked at 99 MiB among completed canonical table runs. Strong
5/6 and branching 5 are plausible solver pilots under 2 GiB. Branching 8
leaves little headroom, especially with a virtual-memory cap. Different t,
JSON output, mCRL2 instantiation and the in-memory eHOA/Knor conversions
have their own peaks. The measured generation results follow.

**Generator pilot results.** The r11703 build regenerated strong data 2 and
4 and branching data 2 from specifications. In all three cases the raw GM
matched the decompressed Keiren member, the eHOA matched SYNTCOMP, and
the split PG and full winner partition matched the shipped fixture.

| Case | Split vertices | Split edges | Compressed bytes | Stage wall seconds | Peak cgroup MiB | Zielonka wall seconds |
|---|---:|---:|---:|---:|---:|---:|
| Strong 5 | 480,104 | 781,064 | 4,209,640 | 18.92 | 791.0 | 0.42 |
| Strong 6 | 643,084 | 1,047,676 | 5,631,264 | 24.22 | 972.2 | 0.57 |
| Strong 8 | 1,036,004 | 1,691,300 | 9,177,962 | 40.00 | 1,669.5 | 0.93 |

Zielonka verified every vertex for Odd in each generated game. Stage wall
seconds sum the target's measured stages, including compression. The
repeated anchor checks are timed separately. The JSON records each stage's
wall time, peak RSS and cgroup peak, tool and input hashes, graph sizes,
and the SHA-256 of both the compressed file and decompressed PG.
[Generated games and provenance](generated/manifest.json)

Branching data 5 produced a **1,134,801-state, 188,652,217-byte eHOA**.
Knor reached the 2 GiB cap before printing any vertices. A repeat on the
same eHOA took 6.07 s, peaked at 2,147,483,648 bytes, and recorded one
cgroup OOM kill. The split size and winner remain unmeasured.

### Generating from specifications

The 2014 corpus used the generator that pinned mCRL2 SVN r11703. Keiren
updated the installer to 201707.1 in July 2017 and directed users needing identical
games to the archive. [Original version pin](https://github.com/jkeiren/paritygame-generator/commit/9c231d98f61940c116215307dd6785334053391c)
[Toolchain change](https://github.com/jkeiren/paritygame-generator/commit/b232950b7d81ccfb54c39fc54115bb68b9531958)

The historical pipeline runs `mcrl22lps -fnD`, `lpssuminst -f`,
`lpsbisim2pbes -b<relation>`, `pbesconstelm` and
`pbes2bes -s0 -rjittyc -opgsolver`. Its stock `mcrl2compilerewriter`
invokes GCC directly. Host stages require a systemd user session with
cgroup v2, GNU time, GNU timeout and the stamped native build.
[Keiren's PBES instantiation](https://github.com/jkeiren/paritygame-generator/blob/c3579ea8c2e04f569efeaf96a07108b166fe2ffe/cases/__init__.py)

```bash
set -eu
stage="$PWD/.cache/cabp-generator"
mkdir -p "$stage"
test -d "$stage/generator/.git" || git clone https://github.com/jkeiren/paritygame-generator "$stage/generator"
git -C "$stage/generator" checkout --detach c3579ea8c2e04f569efeaf96a07108b166fe2ffe
curl -fsSL https://raw.githubusercontent.com/SYNTCOMP/benchmarks/4105caf1f1e5fd3b76657879bfce8021d130cbde/parity/keiren/pg2hoa.py -o "$stage/pg2hoa.py"
cp ../strahler-knors/build/knor "$stage/knor"
```

The pilot uses the r11703 build in `.cache/cabp-generator/build-r11703/build47/stage`
when present. This build used the pristine source, GCC 4.7.2 and Boost 1.49
from Debian Wheezy. The stock JIT compiler linked with the extracted libc
linker script's three names made relative to the library search path. The
source commit, compiler and executable hashes, build settings and commands
are in the [generation manifest](generated/manifest.json).

```bash
PBES_SECONDS=1800 INSTANTIATE_SECONDS=1800 PG2HOA_SECONDS=1800 KNOR_SECONDS=1800 \
  timeout -k 1 1800 bash jupyter-examples/cabp/generator-pilot.sh strong-bisim 2
```

Set `MCRL2_ROOT` to select another local prefix. For the 201707.1 RPM,
also set `MCRL2_RPM` to the official package. That run uses
`CXX="/usr/bin/g++ -include cstdint"` because the 2017 JIT preamble uses
`uintptr_t` without its header. Other local releases and the legacy 202006
Docker fallback use interpreted jitty. An explicitly empty `MCRL2_ROOT`
selects Docker. Its PBES stages have separate 2 GiB containers.

Host stages run serially under `MemoryMax=2G`, swap disabled, CPU quota
100%. Each `.time` file records wall seconds and peak RSS in KiB.
Local runs record the cgroup high-water mark including children in
`.peak_bytes`. The four generation deadlines above default to 600 seconds
and allow up to 1,800. Local Zielonka has a 118-second deadline. Each case
gets a fresh directory in `.cache/cabp-generator/` for inputs, outputs,
hashes, winner IDs and measurements. [Pilot commands](generator-pilot.sh)

### Reproducing the shipped conversion

Run the following command for **strong-bisim 2**, **strong-bisim 4** or
**branching-bisim 2** to start with Keiren's original archive member. The
pilot checks its compressed SHA-256, decompresses it, and uses the same
pinned `pg2hoa.py` and `knor --print-game` stages as a run from specifications.

```bash
timeout -k 1 1800 bash jupyter-examples/cabp/generator-pilot.sh --from-archive strong-bisim 2
```

Local runs check the eHOA and split-PG hashes, vertex and edge counts,
priority histogram, winner at 0 and complete Zielonka partition against the
fixture. Archive runs produce `archive-replay.json`. Larger window-1 cases recheck
strong data 2 and 4 **from specifications**. A branching run first checks its own
data-2 anchor. Each check must pass before generation continues.

The extra vertex originates in PBES instantiation. The corpus-era
`pbes2bes` adds the equation `X1 = X2` and starts exploring the real
initial variable at index 2. In zero-based PGSolver output that gives
`0 2 1 1;`. The 201707.1 instantiator starts its queue with the real
initial variable and emits that variable as the initial state.
[Historical instantiator](https://github.com/mCRL2org/mCRL2/blob/58ea125b47f4f98ab3e6caaf5ece962a3282cdec/libraries/bes/include/mcrl2/bes/bes_deprecated.h#L2226-L2231)
[201707.1 instantiator](https://github.com/mCRL2org/mCRL2/blob/mcrl2-201707.1/libraries/pbes/include/mcrl2/pbes/pbesinst_alternative_lazy_algorithm.h#L616-L618)

| Strong data=2 | Keiren archive / SYNTCOMP | Local 201707.1 | Local 202607.0 |
|---|---:|---:|---:|
| Raw GM vertices / edges | 38,502 / 115,446 | 38,501 / 115,445 | 38,501 / 115,445 |
| GM vertices at priorities 1 / 2 | 1 / 38,501 | 1 / 38,500 | 1 / 38,500 |
| GM Even-owned / Odd-owned | 17,573 / 20,929 | 17,573 / 20,928 | 17,573 / 20,928 |
| Raw GM SHA-256 prefix | `cf913ab77bad` | `a7d439f9fcce` | `461259e82016` |
| eHOA states / out-degree at 0 | 38,502 / 1 | 38,501 / 6 | 38,501 / 6 |
| eHOA SHA-256 prefix | `d83a4b823da6` | `819aafc1d85b` | `a014f0ba3bfb` |
| Split PG vertices / edges | 125,084 / 202,028 | 125,083 / 202,027 | 125,083 / 202,027 |
| Uncompressed split PG bytes | 3,705,510 | 3,709,688 | 3,709,752 |
| Split PG SHA-256 prefix | `f505bc3c78fe` | `9903a8e28e2c` | `8ef2d03629db` |

The entire GM histogram by (priority, owner, out-degree) differs by one
priority-2, Odd-owned vertex of out-degree 1. The archived entry has no predecessors.
Its target has successors 2–7. The local entry's successors are
1, 2, 3, 10464, 10465 and 10466 in both RPMs. Adding an entry would
restore the counts but would still leave different vertex numbers. In the
archived eHOA the entry is `[t] 1`. Its split PG starts with
`0 0 1 38502 "initial";`. Both conversions reproduce the published bytes
from the archived GM.

| Case | Shipped split vertices / edges | Archive replay | 201707.1 split vertices / edges | 201707.1 from specs |
|---|---:|---|---:|---|
| Strong 2 | 125,084 / 202,028 | Exact | 125,083 / 202,027 | Hash mismatch |
| Strong 4 | 339,444 / 551,252 | Exact | 339,443 / 551,251 | Hash mismatch |
| Branching 2 | 875,281 / 1,469,041 | Exact | 875,280 / 1,469,040 | Hash mismatch |

Zielonka verified every vertex for Odd in all six runs. Each archive
replay also matched the shipped winner bitsets by ID. The table gives wall
seconds / peak cgroup MiB for serial stages. Archive timings start with
the downloaded member in the source cache.

| Stage | Archive strong 2 | Archive strong 4 | Archive branching 2 | 2017 strong 2 | 2017 strong 4 | 2017 branching 2 |
|---|---:|---:|---:|---:|---:|---:|
| Read archive member | 0.17 / 22.1 | 0.25 / 24.1 | 0.46 / 29.9 | — | — | — |
| Expand specs | — | — | — | 0.03 / 6.7 | 0.03 / 6.8 | 0.03 / 6.7 |
| Build PBES | — | — | — | 0.15 / 4.7 | 0.14 / 4.7 | 0.17 / 5.3 |
| Instantiate | — | — | — | 11.64 / 352.8 | 13.12 / 353.4 | 16.99 / 353.0 |
| pg2hoa | 0.45 / 23.8 | 1.19 / 54.0 | 3.09 / 126.9 | 0.43 / 24.8 | 1.18 / 55.0 | 3.09 / 127.0 |
| Knor | 1.39 / 154.0 | 4.26 / 506.5 | 11.86 / 1178.1 | 1.25 / 154.5 | 4.10 / 507.1 | 11.84 / 1178.9 |
| Hash | 0.02 / 2.1 | 0.08 / 2.1 | 0.20 / 1.9 | 0.02 / 2.1 | 0.08 / 1.9 | 0.20 / 2.1 |
| Zielonka | 0.10 / 20.0 | 0.30 / 52.3 | 1.46 / 133.0 | 0.09 / 20.0 | 0.28 / 52.1 | 1.46 / 133.0 |
| Compare | 0.57 / 25.7 | 1.31 / 35.3 | 2.00 / 55.7 | 0.53 / 25.8 | 1.30 / 35.6 | 1.93 / 55.5 |
