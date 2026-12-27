# CAV 2027 paper experiments

Run `python3 scripts/paper_bench CONFIG ACTION` at the repository root with Python
3.11 or newer. The harness never builds, downloads, edits the historical
journals or starts more than one measured job. A pilot is separate from main.
Start with a new directory on a persistent filesystem. Never use `/tmp` or tmpfs.
A file named `FROZEN` in the results directory permits only `tables` and `handoffs`.
The harness rejects other actions before opening the lock. Both reporting commands
open the lock and `tables` writes versioned reports.

## Protocol file and staged data

Copy the JSON below to `paper.json` outside the checkout. Replace the three
commit placeholders with full lowercase Git IDs and set the paths and reserves
for the machine. Set `checker` to the compiled certificate checker and
`verify` to Oink’s standalone verifier. The numbers for checker time, previous
CPU charges, shutdown guard and free space are examples. Calibrate them on A.

```json
{
  "schema": "strahler-bench/1",
  "campaign": "cav27-a-01",
  "seed": "cav27-r3-019e769-v1",
  "results": "~/results/cav27-a-01",
  "cache": "~/data/cav27",
  "benchmarks": "~/GIT-repos/benchmarks",
  "paths": {
    "oink": "~/paper-bin/oink", "knor": "~/paper-bin/knor",
    "ad": "~/paper-bin/pg2adot", "pm": "~/paper-bin/pg2pmdot",
    "checker": "~/paper-bin/pg2cert-check", "verify": "~/paper-bin/verify"
  },
  "commits": {
    "library": "FULL_TAGGED_LIBRARY_COMMIT",
    "oink": "FULL_POST_REBASE_SIMD_FORK_COMMIT",
    "upstream": "FULL_OINK_UPSTREAM_PARENT",
    "knor": "9910afe5c31c4595381965ed3236762dd7653609"
  },
  "build_records": ["~/paper-bin/build-manifest.json", "~/paper-bin/fork.diff"],
  "cpu": 0, "jobs": 1,
  "cgroup_parent": "/sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/experiments.slice",
  "check_seconds": 30, "guard_seconds": 2, "prior_cpu_seconds": 0,
  "disk_reserve_bytes": 10737418240
}
```

The header binds the config, binary and harness hashes, Git revision, machine and limits.
Changing a bound field requires a new campaign. Record source URLs, clean commits, build flags,
ISA, assertions, dependencies, CLI inventory, deviations and test logs in the build records.
The runner copies them by hash. Verify the operator-supplied commits before freezing. Use
Knor’s own Oink `594c101`, Lace `a1e5428`, Sylvan `bab1de8` and ABC `806a996`.

### Build the independent verifiers

Build the library's `pg2cert-check` Meson target with zlib and OpenSSL
libcrypto development files installed. At Oink `5dcbb40` the standalone
`src/tools/verify.cpp` is an extra tool, disabled by default. From the same
source checkout used for the solver, build the `verify` target with

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DOINK_BUILD_TOOLS=ON -DOINK_BUILD_EXTRA_TOOLS=ON
cmake --build build --target verify -j 2
```

### Stage the cache

* **K** uses [Figshare 6004130.v1](https://doi.org/10.6084/m9.figshare.6004130.v1).
  Save the version JSON as `figshare.json` with file IDs, sizes and computed MD5s.
  Stage `data.yaml` (10792901), `mlsolver.zip` (10792904), `pgsolver.zip` (10792910),
  `equivchecking-hesselink.zip` (10811282), `modelchecking.zip` (10792907) and
  `equivchecking.zip` (10811291). Inventory checks the 1,037 historical pairs and records
  SHA-256 for each archive and compressed member. Extraction rechecks each archive version
  and member using the wrapped ZIP reader in `gen_keiren.py`. Only [six files](../KEIREN.md)
  permit removal of one exact trailing diagnostic. Both PGs and the removed line are retained.
* **S2** uses `parity.zip` and `selection-audit.json` from
  [syntcomp26v2](https://github.com/SYNTCOMP/benchmarks/releases/tag/syntcomp26v2).
  Inventory checks the CSVs at `3472fb6`, the 484 originals, 432 representatives and ten
  changed hashes. Each selected file goes to `knor --print-game FILE` once per phase.
  A valid conversion needs one vertex labelled `initial`. Failed conversions keep their slots.
* **F** adds 14 K Nester entries to 33 repository fixtures. Expanded hashes identify overlaps.
* For the optional historical recount, stage `SyntComp26_prelim.zip`,
  `identical_games_syntcomp.txt` and `identical_games_renumbered_syntcomp.txt`.

## Machine and budgets

The operator keeps all other work off core 0 and records this in the provenance notes.
The harness checks affinity and leaf limits before exec but cannot prove exclusivity.
Use a dedicated Linux service with another CPU for supervision, delegated cgroup v2 memory
and pids controllers, the user bus and `~/.local/bin/capped`. Without cpuset delegation,
the guard records `cpuset: "unavailable"` and relies on the stopped child’s verified
affinity to CPU 0. The guard inherits the global lock through reap. The launcher sets
`OOMPolicy=continue` on the systemd scope and leaves 256 MiB above the 2 GiB leaf limit
(4 GiB for Knor) so the guard survives a leaf OOM and records it. The header records both limits.
The measured leaf has zero swap, group OOM and a CPU quota when available. The guard checks
wall and aggregate CPU. The outer watchdog kills the scope and waits at most five more seconds.
Overshoot uses the child’s release time and stays null without a measured interval.

The 540,000 CPU-second ceiling covers guarded solver attempts, Knor conversions and verification.
Preflight and offline analysis, including tables, handoffs and pilot reports, are excluded.
Reserve 14,400 seconds for pilot, 25,920 for main conversions and 31,275 for overhead. Charge
prior work explicitly. Measured CPU replaces the reservation including its shutdown allowance.
An unmatched reservation costs its full amount. Calibrate `check_seconds` and leave space for
a full round of uncompressed exports, the largest expanded input and temporary copies.

## Pilot and sign-off

```sh
cfg=$HOME/paper.json
python3 scripts/paper_bench "$cfg" inventory
python3 scripts/paper_bench "$cfg" plan --phase pilot --preparation
python3 scripts/paper_bench "$cfg" prepare --phase pilot
python3 scripts/paper_bench "$cfg" plan --phase pilot
python3 scripts/paper_bench "$cfg" pilot
python3 scripts/paper_bench "$cfg" handoffs --phase pilot
python3 scripts/paper_bench "$cfg" tables --phase pilot
```

Planning prints JSONL with selections, costs, IDs, order, limits and commands without running solvers.
The pilot draws four games per member-size quartile per set plus the ten changed eHOAs for conversion.
RQ1 and the upper fixed requests get 20 seconds. The first draw per quartile gets two more RQ1 rounds.

Review the pilot table and diagnostics. The timing margin is the larger of log(1.05) and the pooled
90th percentile of absolute log deviations for triples with median at least 0.1 s. Diagnose fewer
than ten qualifying triples, p90 relative deviation over 10% or over 5% status flips at 15 s.
The 20 s core is recommended if at least 20% time out at 15 s and at least 5% are rescued by 20 s.
Check core isolation, limits, storage, backend reporting and timing overhead on the target machine.
Resolve unknown routes and certificate discrepancies before main.

Save the printed digest with the decision in `$HOME/decision.json`. Include `diagnosis` if flagged
and `amendment` for a different recommendation or five measured RQ4 rounds.

```json
{
  "pilot_sha256": "DIGEST_PRINTED_BY_PILOT",
  "approved_by": "OWNER", "date": "YYYY-MM-DD",
  "preflight_passed": true,
  "seconds": 15, "rounds": 3,
  "studies": ["rq1", "rq2", "rq3", "rq4", "rq5"]
}
```

## Main, timing and recovery

```sh
python3 scripts/paper_bench "$cfg" plan --preparation
python3 scripts/paper_bench "$cfg" prepare --decision "$HOME/decision.json"
python3 scripts/paper_bench "$cfg" plan
python3 scripts/paper_bench "$cfg" main
```

Select studies only in the signed decision. Execution follows frozen order. Before the first timed
solver in each phase, automatic preflight runs each distinct pilot or RQ1–RQ5 command on
`tests/games/split_winners.pg`. Each needs native evidence and an independently verified complete
export. An inventory or empty export fails. Resume reuses the successful receipt for that plan.

Keep staged PGs immutable. Before each solve the runner checks the file against its frozen SHA-256.
The independent checker hashes the exact bytes it parses. After each timed round the check pass
syncs, hashes and compresses artifacts and audits exports. Inputs and exports share the page cache.
There is no flush. Input reads and dirty export pages can affect later timings and memory peaks.

Wall time measures tool cost from child release through descendant reap, including startup, parsing,
native verification and export. The independent audit runs separately. Oink’s `solving took` appears
in `result.timing_parts_ns.solving` when present. Library times have no per-phase attribution.

| Study | Frozen requests |
|---|---|
| RQ1 | Oink `--zlk`, `--tl`, `--npp`, `--bsspm`, `--gpm-strahler`, `--strpm-simd -c ratio`, `--sspm-simd` with `-w 1 --no -v -o`, plus library Z, A0, Y0 and P0 |
| RQ2 | Both methods on the chain and (2, min(7, floor(log2 N))), plus a 12-pair grid on 12 draws per set with aliases linked |
| RQ3 | Four search orders with shaving on and off, plus skip controls, on 60 draws per set |
| RQ4 | PM scalar/SIMD and AD scalar/fused/packed/dirty on 24 draws per set, plus (1,0) and (3,2) on four eligible controls per set |
| RQ5 | P0, Y0, zlk and both SIMD arms at 180 s, six extensions at 600 s and ladders at 60 s for (2,1), (2,3) and (2,5) subject to budget cuts |

The 20 s core includes only RQ1 and the two primary RQ2 pairs. Inspect `skipped` for cuts.
P0 requests SIMD, skip-chain-tab, iterative shaving and `--prefix-floors`. Both RQ4 PM backends
also request floors, including fixed controls. All other PM requests use `--no-prefix-floors`.
The matched RQ3 comparison is P0 against `P.skip-chain-tab.on`. Preflight requires a compatible CLI.
A0 and Y0 request dirty with skip-chain-scc and skip-chain-tab respectively. See [SIMD.md](../SIMD.md).

RQ4 compares requested configurations. Compare PM scalar with SIMD, AD scalar with fused,
fused with dirty, and packed with dirty. Take the reported backend from the tool’s own output
(`result.backend_counts` and retained stderr). In the paper tables, flag rows where the tool
reports a fallback, such as fused execution instead of packed or an all-seeded pass skipping
lifting. Leave silent paths unknown. A backend label cannot establish which instructions ran.

```sh
python3 scripts/paper_bench "$cfg" resume --phase pilot
python3 scripts/paper_bench "$cfg" resume
python3 scripts/paper_bench "$cfg" check
python3 scripts/paper_bench "$cfg" check --replay review-1
python3 scripts/paper_bench "$cfg" handoffs
python3 scripts/paper_bench "$cfg" tables
```

Both `prepare` and phase resume retry `missing_input`. Restore missing sources to allow the
solver plan to freeze. Captures resume at the check pass. Replay labels are idempotent and
cannot promote a failed first check. Interrupted jobs can retry. An `infrastructure_error` stays in
the journal and does not count as a trial. Resume retries the job once and stops on a second
infrastructure error. RQ4 restarts an incomplete block
with a new warm-up and all three or five rounds. After following `supersedes`, only a complete
block from one session contributes matched medians. `split_blocks` lists excluded blocks.
Original observations remain in the journal and the points or exclusions table.

### Supplementary campaign

[The separate config](paper-supplementary.json) uses the frozen `~/paper-bin/oink`
at `5dcbb40` for v0.2.0. Its `build_records` entry covers both Oink releases.
Both target generic x86-64, including the CLI and Lace. The STRPM kernels use
SSE2. Both binaries also dispatch large bitset counts to AVX2 on this machine.

Build the supplementary library and tools in Release mode with assertions disabled.
This keeps Y's extra debug validation solves out of the measurements. Use a separate
build with assertions enabled for tests. Add `--reconfigure` to `meson setup` for an
existing build directory.

```sh
~/.local/bin/capped meson setup build-supp --buildtype=release -Db_ndebug=true
~/.local/bin/capped meson compile -C build-supp -j2 strahler pg2adot pg2pmdot pg2cert-check
```

The config's `studies` list selects a separate main phase without a pilot or Knor conversions.
Use `inventory`, `prepare`, then `plan` as above. Here `cache` points to the read-only
cav27-a-06 results and `benchmarks` contains the v0.1.0 build of `tc`. Preparation copies
the selected PGs into the new results directory and checks their frozen digests.

Each game has one seeded block, one run per arm and a 2 GiB limit per solver.

| Study | Selection and commands | Solver ceiling |
|---|---|---|
| release | The 60 RQ3 Keiren games. Both Oink versions use `--strpm-simd -w 1 --no -v -o FILE PG`. Only v0.2.0 adds `-c ratio`. | 120 × 15 s = 30 min |
| nester | The 14 Keiren Nester and seven Nester-μ games. A and Y request dirty and fixed `k=floor(n/2)+1`, `t=k-1` from the family parameter, with no shaving. | 42 × 180 s = 2 h 6 min |
| counters | `tc N` for N = 4, 8, 12, 16, 20, 24 bits, with the five primary RQ5 arms. | 30 × 180 s = 1 h 30 min |

The optional `paths.oink_v010` names the old solver. Its ratio order is built in.
It logs dispatch without `-t` (per-vertex trace). Both releases use `-v` for native
verification and the same independent checker and verifier for the full solution.
The ceilings exclude independent checks and shutdown.

The Nester host parameters `(k,t)` form a fixed experimental bound. The ν-first index determines `k`.
It does not establish that `t=k-1` supplies enough leaves or that the μ-first
index fits. A partial is an outcome under this bound. There is no search or retry.
Preflight uses a 64-vertex chain for these arms to check dirty visits and Y's
recursive rank path. Measured commands keep `--stats` and omit backend diagnostics.

Under Appendix B.6, `result.attractors` counts each distinct non-TOP lazy label
examined once per snapshot, even when vertices share a label or labels share a
traversal. Ordinary lifting (A) evaluates every occupied lazy label, including
in scalar mode. Symmetric lifting (Y) does the same in eager recursive checks,
even if replay stops early. For recursive domains below 64 vertices, tracing or
scalar fallback, Y tests labels in vertex order and stops at the first failure.
It counts the failing lazy test if reached and skips all unexamined labels.
This difference follows from which tests the algorithms evaluate. Both use the
same definition. Y also counts each explicit recursive attractor call once.
Totals include both players' lifting passes, including Y's completion passes,
across all attempted hosts and rounds. Regular checks, TOP, shaving, seeding
and verification contribute no tests.

In `pairs.jsonl`, Nester has one row each for plain ν, plain μ and compact ν.
Only verified complete solves count toward the four coverage categories.
`partials` lists the unverified games with partial results by arm, even if the
partial certificate passed checking. Wall seconds and attractor counts are
medians over joint solves. Each ratio is the median of per-game A/Y ratios
with positive Y denominators. A null median means no qualifying pair.

## Reading the evidence

`handoffs` counts every SIMD attempt in the phase, including failures with a TL message.
It reads outstanding captures and exits nonzero if any remain uncommitted. Resume before
using the counts. A reservation abandoned before the guard starts is recorded as `not_started`
in the event journal and contributes no attempt or coverage observation. STRPM needs
`Solved with k = K, t = T` for PM-only. Its fallback reports unsolved vertices. SSPM emits
`solved with … lifts, … lift attempts, max l …` or the explicit bit-budget fallback. Its last pass
can supply residual size. “Whole game” means all n vertices remained and no PM trial solved
anything. Other known sizes read “residual r of n”. Missing sizes and final budgets stay null.
A verified complete `route_unknown` counts in coverage and pairs. It stays out of
PM-only counts and makes `handoffs` exit nonzero.
Unresolved attempts preclude an all-games claim.

[Terminal rows](../scripts/paper_bench/run.schema.json) in `runs.jsonl` carry the session, job and
attempt IDs. `events.jsonl` records sessions, reservations and debits. A torn tail is preserved and
writing resumes in a new segment. Interior corruption stops import. Never edit journals.
Times use integer nanoseconds unless marked `_usec`. Memory and I/O use bytes. Absent swap peaks
are null. `artifact_volume_bytes` includes logs and metadata. `export_bytes` counts only the native
solution or certificate. Raw stderr is retained losslessly. Artifact paths are relative to results.

Each checker job runs `pg2cert-check audit.json /path/to/verify`. It reads the
same-run gzip export. For Oink it retains the original moves. For PM and AD it
checks the certificate and extracts moves from progress, traps and attractors.
It checks each target's range and edge before replacing itself with
`verify verify.pg verify.sol` in the same guard and time
budget. The guard captures verifier diagnostics in `err`. A successful independent
verdict requires both checks. A verifier rejection (exit 255) or certificate
rejection (exit 2) quarantines the result. Missing shave evidence (exit 3)
remains unsupported.

The checker numbers vertices densely in `verify.pg` and `verify.sol` in ascending
order of original ID. The partition and pass hashes keep the original IDs.
The game retains the original priorities, owners and distinct successors.
Oink requires a total solution, so for partial certificates the checker
rules out opponent escapes and chosen moves to
unresolved vertices, then isolates those vertices as winning self-loops in a
temporary `verify.pg`. Only the certified winners enter the partition. The checker
row records only the SHA-256 hashes of `verify.pg` and `verify.sol` in
`result.verify_sha256`. The pinned checker can regenerate both files from the
original game and solver export.

The checker stores little-endian uint64 IDs and uint8 winners (0 Even, 1 Odd, 2 unresolved).
The library’s `native_start` must match the PG start (default 0) and its certified winner.
For Knor the published answer uses the vertex labelled `initial`. Peer conflicts are
quarantined. The table directory digest includes the reporting semantics version.
`tables` regenerates versioned inputs,
points, exclusions, coverage, pairs, matched repeats, witness frontiers and RQ1 cactus curves by
collection. Coverage uses the first measured trial even after replacement and includes pending
jobs and failures. Frozen full-panel arms retain unprepared slots even if none are ready.
`P.upper` and `A.upper` group the size-dependent upper requests by method. Sampled requests use
their frozen selections. See `summary.json` for preparation counts and `inputs.jsonl` for reasons.

The Meson `cert-check` test compares C and Python certificate verdicts separately
from end-to-end strategy checks. Set `OINK_VERIFY` to the absolute path of the
pinned verifier for those checks. Without it, the test uses the Python oracle.

Run `~/.local/bin/capped -m 2G pytest -q tests/test_paper_bench.py` for the offline tests.
