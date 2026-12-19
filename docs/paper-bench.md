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
    "oink": "~/paper-bin/oink",
    "ad": "~/paper-bin/pg2adot",
    "pm": "~/paper-bin/pg2pmdot",
    "knor": "~/paper-bin/knor",
    "checker": "/usr/bin/python3"
  },
  "commits": {
    "library": "FULL_TAGGED_LIBRARY_COMMIT",
    "oink": "FULL_POST_REBASE_SIMD_FORK_COMMIT",
    "upstream": "FULL_OINK_UPSTREAM_PARENT",
    "knor": "9910afe5c31c4595381965ed3236762dd7653609"
  },
  "build_records": ["~/paper-bin/build-manifest.json", "~/paper-bin/fork.diff"],
  "cpu": 0,
  "jobs": 1,
  "cgroup_parent": "/sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/experiments.slice",
  "check_seconds": 30,
  "guard_seconds": 2,
  "prior_cpu_seconds": 0,
  "disk_reserve_bytes": 10737418240
}
```

Record source URLs, tag, clean trees, compiler, linker, ABI, flags, ISA,
assertions, dependency and submodule revisions, CLI inventory, build and test
logs and any deviations in the build records. These files are copied by hash.
Source commits are operator attestations. Verify the binaries against the
records before freezing. Use the converter's own Oink `594c101`, Lace
`a1e5428`, Sylvan `bab1de8` and ABC `806a996`. The timed fork is separate.
The header binds the config, executable hashes, harness code, repository
revision, system and limits. Changing any bound field requires a new directory.

Stage these files in the cache before inventory.

* For [Figshare 6004130.v1](https://doi.org/10.6084/m9.figshare.6004130.v1),
  save the article version JSON as `figshare.json` with its `files` array
  including `id`, `size` and `computed_md5`. Save `data.yaml` (10792901),
  `mlsolver.zip` (10792904), `pgsolver.zip` (10792910),
  `equivchecking-hesselink.zip` (10811282), `modelchecking.zip` (10792907)
  and `equivchecking.zip` (10811291). K requires exactly the 1,037 pairs in
  both `keiren/results.csv` and the schema-2 Keiren extra journal. The runner
  uses the wrapped ZIP offset reader from `gen_keiren.py`. Only the six files
  in [KEIREN.md](../KEIREN.md) allow one exact trailing diagnostic. The
  stored bytes, raw PG, removed line and cleaned digest remain available.
* Stage `parity.zip` and `selection-audit.json` from
  [syntcomp26v2](https://github.com/SYNTCOMP/benchmarks/releases/tag/syntcomp26v2).
  Inventory runs `git show` at `3472fb6` for the two release CSVs and
  `parity/duplicates.csv`, checks file hashes and joins the 484 originals
  to the 432 enabled representatives. The ten new hashes are checked against
  every original in the corresponding group. Each selected eHOA goes to
  `knor --print-game FILE` once per phase, even on unsupported acceptance.
  The converter's exit, streams, acceptance and validation outcome are separate.
  A valid game requires one vertex labelled `initial`. Failed conversions keep
  their denominator slots. Recover missing or damaged release files before
  inventory and rerun inventory with the same frozen inputs.
* RQ5 reads 14 K Nester entries and 33 local fixtures from the repository's
  family manifests. The compact Nester 7 hash is compared to the generation
  record. Expanded hashes identify overlaps with K and S2.
* Optionally stage `SyntComp26_prelim.zip`, `identical_games_syntcomp.txt`
  and `identical_games_renumbered_syntcomp.txt` for the historical recount.
  `historical.json` keeps those data separate from experimental observations.

## Machine and budgets

Use a dedicated Linux service with CPU 0 reserved, at least one other allowed
CPU for supervision, delegated cgroup v2 memory and pids controllers, and
permission to create child cgroups in the user's `experiments.slice` scopes.
The user bus and the owner's `~/.local/bin/capped` must be available.
The supervisor moves off CPU 0. Every launch uses
`capped -m 2G -t 64 taskset -c 0` (4G for conversion). Here 64 is a task count.
The guard creates a separate measured leaf, stops the child before exec, sets
zero swap and group OOM, uses a cpuset and CPU quota when delegated and
checks the limits. Without cpuset delegation the system's `libseccomp.so.2`
locks the inherited pin by denying affinity changes. Missing controls stop
execution. The guard subreaps descendants, checks elapsed time and aggregate
CPU and uses `cgroup.kill` on expiry. The supervisor, capture, input checks,
audit and file processing are outside solver time. The scope cap also covers
the guard's own memory. No global machine setting is changed.

The plan reserves 14,400 CPU seconds for pilot, 25,920 for main conversions
and 31,275 for overhead within 540,000 seconds. Each admission checks actual
debits, its own full limit and the shutdown guard. An unmatched reservation
is charged in full. Charge previous builds and acquisition explicitly. Measure
pilot storage, allow for the largest expanded input, all exports and an extra
temporary copy, and set the space guard accordingly. Storage and checker
requirements for large cases need validation on A. The Python checker can
exceed its own cap. These cases stay native-only.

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

The two planning calls print the ranked selection, skips, quotas, counts,
worst seconds, ordered IDs, limits and expanded first-attempt commands as
JSONL. They launch no solver. Solver expansion uses prepared PG digests.
Pilot preparation takes four draws in each member-size quartile per set,
plus the ten changed eHOAs for conversion only unless already drawn.
Pilot uses 20 s for each RQ1 arm and the upper PM and AD requests. The first
draw in each quartile gets two more RQ1 rounds. No replacements are drawn.

Review the pilot table and diagnostics before signing. It reports per-triple
spread, crossings, log ratios and the larger of log(1.05) and pooled p90
absolute log deviation from the median for medians of at least 0.1 s.
Diagnose fewer than ten qualifying triples, p90 relative deviation over 10%
or more than 5% status flips at 15 s. At least 20% timed out at 15 s and
at least 5% rescued by 20 s recommends the 20 s core. Check CPU isolation,
both certificate paths, repair, nonzero start, clipping, retry recovery,
reported backend and dispatch, storage and reporting overhead on disposable
fixtures. Resolve missing limits, output loss, unknown successful dispatch
and verification discrepancies before main. The harness cannot certify
reporting-on/off equivalence on the operator's builds.

Save the printed pilot digest with a dated decision, for example in
`$HOME/decision.json`. Include `diagnosis` if flagged and `amendment` for
a departure from the recommendation or five measured RQ4 rounds.

```json
{
  "pilot_sha256": "DIGEST_PRINTED_BY_PILOT",
  "approved_by": "OWNER",
  "date": "YYYY-MM-DD",
  "preflight_passed": true,
  "seconds": 15,
  "rounds": 3,
  "studies": ["rq1", "rq2", "rq3", "rq4", "rq5"]
}
```

## Main, recovery and replay

```sh
python3 scripts/paper_bench "$cfg" plan --preparation
python3 scripts/paper_bench "$cfg" prepare --decision "$HOME/decision.json"
python3 scripts/paper_bench "$cfg" plan
python3 scripts/paper_bench "$cfg" main
```

The full main plan freezes before the first timed solver. To run by question,
replace the last command with the following sequence.

```sh
for rq in rq1 rq2 rq3 rq4 rq5
do
    python3 scripts/paper_bench "$cfg" main --rq "$rq" || break
done
```

* RQ1 uses Oink `zlk tl npp bsspm gpm-strahler strpm-simd sspm-simd` and
  library `Z A0 Y0 P0`. Only STRPM gets `-c ratio`. Oink uses
  `-w 1 --no -v -o`. No `pp` appears in the frozen plan.
* RQ2 uses both fixed methods on the chain and (2, min(7, floor(log2 N))),
  plus the 12-pair grid on 12 draws per set. Identical requests link back
  to the primary run. Clipping is checked separately by player.
* RQ3 crosses the four search orders with shaving and adds the skip and
  matched floor contrasts, 20 arms on 60 draws per set.
* RQ4 draws 24 games per set by size and depth. Its six controls are PM
  scalar/SIMD and AD scalar/fused/packed/dirty. Four eligible controls per
  set add (1,0) and (3,2) blocks with fixed PM repeating. Round zero warms
  each block before three or five measured rounds.
* RQ5 compares P0, Y0, zlk and both SIMD Oink arms at 180 s. Six extensions
  use 600 s. Ladders use 60 s at (2,1), (2,3) and (2,5). The library lacks
  the reviewed padding hook. Adding SSPM to all 47 cases costs 8,460 s.
  With all inputs ready, the default plan cuts the extensions first if
  needed, then unpadded ladders and finally the family comparison. See
  `skipped` for the actual cuts. The 20 s core runs only RQ1 and full RQ2.

P0 requests SIMD, skip-chain-tab, iterative shaving and floors. A0 and Y0
request dirty, with skip-chain-scc and skip-chain-tab respectively. The
[backend guide](../SIMD.md) identifies fused as a scalar queue, so fused
appears only in RQ4. Backend reports can include scalar fallback. A request
or reported path alone cannot establish that a vector instruction ran.

```sh
python3 scripts/paper_bench "$cfg" resume --phase pilot
python3 scripts/paper_bench "$cfg" resume
python3 scripts/paper_bench "$cfg" check
python3 scripts/paper_bench "$cfg" check --replay review-1
python3 scripts/paper_bench "$cfg" handoffs --rq rq1
python3 scripts/paper_bench "$cfg" handoffs
python3 scripts/paper_bench "$cfg" tables
```

Use the command appropriate to the interrupted phase. Repeat `prepare` to
resume staging. A committed capture with a pending audit resumes at the
audit. Only interrupted jobs receive another attempt. Repeating a replay
label is idempotent. Explicit replay never promotes a failed first check.
Timeout, OOM, crash, partial and rejection all remain observations. A failed
infrastructure check blocks that job. Correct the setup before a fresh
campaign. Recovery preserves a torn final line and starts another numbered
segment. Interior corruption stops import. Never edit journals.

## Reading the evidence

`handoffs` counts **every attempt** by set and SIMD arm, including failed
attempts with a TL message. Inspect `handoffs`, `unknown`, `missing_size`,
`unverified` and `verified_pm_only` together with manifest coverage. Zero
observed handoffs with unresolved cases cannot support the all-games claim.
`result.handoff_n` comes from STRPM's unsolved count or SSPM's last pass.
`whole-game TL` denotes a residual equal to the initial vertex count. That
alone cannot distinguish a depth bypass from no progress. The current log
does not generally give residual edge count. Release STRPM may print only
bounds at fallback. Those are never substituted for final k,t. SSPM logs
the bit budget as k and has no separate t. Missing values are null.

`runs.jsonl` follows [run.schema.json](../scripts/paper_bench/run.schema.json).
One terminal line describes one conversion, solver or checker attempt.
`events.jsonl` records sessions, reservations and debits. Header and frozen
JSON manifests use sorted keys, compact separators, UTF-8 and no trailing
newline. SHA-256 digests are lowercase hex. The logical job binds the
protocol and build, phase, series, collection, key, digest, arm, repetition,
warm-up and deadline. The run ID hashes the pair of job ID and attempt number.
Sampling hashes NUL-separated seed, series, purpose, set, key, repetition
and arm without a trailing separator beyond any empty field. See `plan.py`
for cell cycling, tie-breaking, rotation and reversal.

Times ending in `_ns` are integer nanoseconds. UTC is RFC 3339. Raw cgroup
`*_usec` counters use microseconds. Memory and I/O use bytes. RSS is the
maximum reported by wait4. Cgroup peak includes charged cache. Use artifact
paths relative to results and the recorded codec. Large streams are gzip
objects keyed by raw digest. Checkers validate the original graph and
export, then store one little-endian uint64 ID and uint8 code per vertex
(0 Even, 1 Odd, 2 unresolved). Peer checks compare known IDs, quarantine
conflicts and keep published start disputes separate. Native and independent
rows stay immutable. Current binaries do not export every failed pass,
graph permutation, fallback reason or phase timing. Unavailable evidence
is left null or absent. No instruction-level or height attribution follows.

The single `tables` command regenerates a versioned directory with
`summary.json`, `inputs.jsonl`, `new-ehoa.jsonl`, `points.jsonl`,
`excluded.jsonl`, coverage, paired and repeat ratios, witness frontiers and
SVG cactus curves. Outcome matrices also show TL handoffs. Points carry
run IDs, checked evidence and source keys.
Use first measured trials for coverage, exclude pilot and warm-ups, and
keep the native and checked classifications distinct. For example, these
are projections of terminal rows in capture order.

```jsonl
{"stage":"solver","termination":{"status":"complete"},"checks":{"native":"passed","independent":"pending"}}
{"stage":"solver","termination":{"status":"partial"},"result":{"complete":false}}
{"stage":"solver","termination":{"status":"timeout","deadline_hit":true,"signal":9,"oom_kill":false}}
{"stage":"checker","termination":{"status":"independent_check_failed","exit_code":1}}
```

Run only the short offline tests with `capped -m 2G pytest -q tests/test_paper_bench*.py`.
