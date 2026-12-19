# CAV 2027 paper experiments

Run `python3 scripts/paper_bench CONFIG ACTION` at the repository root with Python
3.11 or newer. The harness never builds, downloads, edits the historical
journals or starts more than one measured job. A pilot is separate from main.
Start with a new directory on a persistent filesystem. Never use `/tmp` or tmpfs.

## Protocol file and staged data

Copy the JSON below to `paper.json` outside the checkout. Replace the three
commit placeholders with full lowercase Git IDs and set the paths and reserves
for the machine. The checker path selects the Python interpreter for the
independent `paper_bench.check` module. The numbers for checker time, previous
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
    "ad": "~/paper-bin/pg2adot", "pm": "~/paper-bin/pg2pmdot", "checker": "/usr/bin/python3"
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

Use a dedicated Linux service with CPU 0 reserved, another CPU for supervision, delegated
cgroup v2 memory, pids and cpuset controllers, the user bus and `~/.local/bin/capped`.
The guard inherits the global lock through reap. It checks the stopped child’s affinity and
leaf limits before exec. The launcher uses `capped -m 2G -t 64 taskset -c 0` (4G for Knor).
The measured leaf has zero swap, group OOM and a CPU quota when available. The guard checks
wall and aggregate CPU. The outer watchdog kills the scope and waits at most five more seconds.

Of 540,000 CPU seconds, reserve 14,400 for pilot, 25,920 for main conversions and 31,275 for
overhead. Charge earlier work explicitly. Each admission includes the shutdown guard.
A recorded debit replaces its reservation. An unmatched reservation costs its full amount.
Calibrate `check_seconds` for preparation and checks, and leave space for a full round of
uncompressed exports, the largest expanded input and temporary copies.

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
solver in each phase, automatic preflight runs every distinct command and environment on
`tests/games/split_winners.pg`. Each needs native evidence and an independently verified complete
export. An inventory or empty export fails. Resume reuses the successful receipt for that plan.

**Cache policy.** Preparation records each PG digest. Launch and resume trust the staged PGs without
scanning the corpus. Keep the inputs immutable. Within one game, series and repetition, timed arms run
back-to-back with only launch, admission and recovery bookkeeping between them. The check pass then
syncs, hashes and compresses artifacts and independently audits exports before the next round.
There is no cache flush. Wall time spans release through descendant reap, including native verification
and export. Oink’s `solving took` is separate in `result.timing_parts_ns.solving`.

| Study | Frozen requests |
|---|---|
| RQ1 | Oink `--zlk`, `--tl`, `--npp`, `--bsspm`, `--gpm-strahler`, `--strpm-simd -c ratio`, `--sspm-simd` with `-w 1 --no -v -o`, plus library Z, A0, Y0 and P0 |
| RQ2 | Both methods on the chain and (2, min(7, floor(log2 N))), plus a 12-pair grid on 12 draws per set with aliases linked |
| RQ3 | Four search orders with shaving on and off, plus skip controls, on 60 draws per set |
| RQ4 | PM scalar/SIMD and AD scalar/fused/packed/dirty on 24 draws per set, plus (1,0) and (3,2) on four eligible controls per set |
| RQ5 | P0, Y0, zlk and both SIMD arms at 180 s, six extensions at 600 s and ladders at 60 s for (2,1), (2,3) and (2,5) subject to budget cuts |

The 20 s core includes only RQ1 and the two primary RQ2 pairs. Inspect `skipped` for cuts.
P0 requests SIMD, skip-chain-tab and iterative shaving. The supplied build lacks prefix floors,
so P0 duplicates the RQ3 PM skip-chain-tab arm and cannot estimate a floor effect.
A0 and Y0 request dirty with skip-chain-scc and skip-chain-tab respectively. See [SIMD.md](../SIMD.md).
Backend requests and logs alone cannot establish executed vector instructions.

```sh
python3 scripts/paper_bench "$cfg" resume --phase pilot
python3 scripts/paper_bench "$cfg" resume
python3 scripts/paper_bench "$cfg" check
python3 scripts/paper_bench "$cfg" check --replay review-1
python3 scripts/paper_bench "$cfg" handoffs --rq rq1
python3 scripts/paper_bench "$cfg" handoffs
python3 scripts/paper_bench "$cfg" tables
```

Both `prepare` and phase resume retry `missing_input`. Restore missing sources to allow the
solver plan to freeze. Captures resume at the check pass. Replay labels are idempotent and
cannot promote a failed first check. Interrupted jobs can retry. A partially run RQ4 block restarts
with a new logged warm-up and all three or five rounds. `split_blocks` identifies blocks spanning
sessions, which are excluded from matched medians. Original attempts remain in the journal.

## Reading the evidence

`handoffs` counts every SIMD attempt, including failures with a TL message. STRPM needs
`Solved with k = K, t = T` for PM-only. Its fallback reports unsolved vertices. SSPM emits
`solved with … lifts, … lift attempts, max l …` or the explicit bit-budget fallback. Its last pass
can supply residual size. Missing budgets stay null. A verified `route_unknown` counts as unsolved
and makes `handoffs` exit nonzero. Unresolved attempts preclude an all-games claim.

[Terminal rows](../scripts/paper_bench/run.schema.json) in `runs.jsonl` carry the session, job and
attempt IDs. `events.jsonl` records sessions, reservations and debits. A torn tail is preserved and
writing resumes in a new segment. Interior corruption stops import. Never edit journals.
Times use integer nanoseconds unless marked `_usec`. Memory and I/O use bytes. Absent swap peaks
are null. `artifact_volume_bytes` includes logs and metadata. `export_bytes` counts only the native
solution or certificate. Raw stderr is retained losslessly. Artifact paths are relative to results.

The checker stores little-endian uint64 IDs and uint8 winners (0 Even, 1 Odd, 2 unresolved).
It compares the library’s `native_start` with that ID’s certified winner, separately from the Knor
start and published answer. Peer conflicts are quarantined. `tables` regenerates versioned inputs,
points, exclusions, coverage, pairs, matched repeats, witness frontiers and RQ1 cactus curves by
collection. Coverage includes pending first trials and failures. Full-panel arms also include
unprepared slots. Sampled requests use their frozen selections. See `summary.json` for preparation
counts and `inputs.jsonl` for individual reasons.

Run `~/.local/bin/capped -m 2G pytest -q tests/test_paper_bench.py` for the offline tests.
