# Fixed-host STRPM cap probes

A probe can advance several labels past a prefix of the current host tree in one worklist step. It operates within one `pm_lift` pass, for one measured player P, one host (k, t, depth d) and one active total arena A. Write Q for P's opponent. The domain is the ordered leaves plus TOP. Ordinary lifting starts at the bottom and maintains μ ≤ μ*, where μ* is the **least valid labelling of this fixed problem**.

## Which edges can witness progress?

Component 0 is the most significant. Cutoff c includes components 0 through c. The root has c = −1 (empty prefix), proper internal subtrees have 0 ≤ c < d−1, and the last component identifies a leaf. Let a be a finite seed label. The bucket S consists of the active finite vertices whose current label agrees with a through c.

For source priority p, the native comparison index π is d−1−⌊p/2⌋ for measured Even, or d−1−⌊(p+1)/2⌋ for measured Odd. The edge is strict when p has Q's parity. For each active edge occurrence v → w out of S, compare a with μ(w) through min(π,c). TOP exceeds every finite prefix, including the root.

| Condition in order | Destination in the auxiliary game |
| --- | --- |
| a compares smaller, or compares equal with π ≤ c on a strict edge | Absorbing Q-winning sink (blocked) |
| Unblocked and either w lies outside S or π ≤ c | Absorbing P-winning sink (optimistic escape) |
| Otherwise | Retain v → w with the original owners and priorities |

Parallel edges contribute separately. Edges outside A are ignored. In particular, when π > c, equality through c leaves room for strict progress deeper in the subtree.

## Why the jump is safe

Consider the members of S whose **least** label still agrees with a through c. At its vertices P can choose a μ*-progressive edge, and at Q's vertices every active edge is μ*-progressive. Such an edge passes the blocked-edge test because its source prefix is fixed and μ(w) ≤ μ*(w). If retained, its destination also stays in this set. Its current prefix equals a, and progress at π > c rules out a larger least prefix. Following these edges either reaches the P sink or satisfies P's max-parity condition. An infinite progressive play with maximal recurring priority of Q's parity would strictly decrease the corresponding finite prefix infinitely often. Thus a Q-winning certificate in the auxiliary game excludes the entire prefix for its certified vertices.

The probe tries the two largest distinct Q-parity priorities r at internal sources (π > c). Within vertices of priority ≤ r, take the greatest set where Q can stay or reach its sink (one staying move at Q vertices, every move at P vertices). Compute the restricted Q-attractor to priority r or the Q sink. If it covers the trap, Q can repeatedly force r or reach its sink. Otherwise refine to the reached set. Only closed, covered traps contribute after at most eight rounds per threshold. Finally take the Q-attractor in S to their union or the Q sink, counting optimistic exits as escapes.

Advance every vertex in that attractor to the native successor of a **copy** of the seed at c. This is the first leaf beyond the prefix, or TOP. Each update preserves μ ≤ μ*. Ascending vertex-ID order and the native dirty stack schedule predecessor work, and ordinary lifting continues to the same least fixed point. A rightmost proper prefix can jump to TOP. A root jump always does. TOP excludes a finite certificate for P on this host. A root proof may depend on existing bounded-host TOP values. Only the usual verification, finite dominions and shaving attractors certify winners of the original game.

## Cache lifetime and scheduling

Each snapshot owns a prefix anchor and cutoff. It records each active destination's sign and first differing component, the bucket membership, and the blocked count for each member. Successful ordinary lifts (including already-dirty vertices) and jumps move the changed vertex to the front of a timestamped journal. A hit replays the latest value once per changed destination since the snapshot. Each changed edge occurrence adjusts its surviving predecessor's count. An entering member scans its outgoing edges after the updates. A previous empty answer can be reused if membership and edge classifications still agree. Debug builds with assertions check refreshed snapshots against direct scans.

Slots are direct-mapped by cutoff, at most 16. A 192 MiB budget covers the per-vertex slot indices and journal, sized for the original vertex count. Slot headers and scalar anchor buffers are additional. Optional allocation failures fall back to full scans or trap rebuilds. Failure of either base scratch array ends probing for the pass. All state expires at pass exit. A player change, host change or new shaving round starts again from the native bottom labels, even when k and t repeat.

| Environment setting | Effect |
| --- | --- |
| `STRAHLER_PM_CAP_OVERFLOW` | Unset or `off` selects ordinary lifting. `prefix` rotates through proper cutoffs, `root` uses −1, and `all` cycles from −1 through d−2. Probes need k ≥ 2 and d ≥ 1. Ordinary STRPM supports the singleton host (k = 1). Depth one permits only the root. |
| `STRAHLER_PM_CAP_SCHEDULE` | Unset or `round-robin` uses the rotation above. `hot` changes proper-prefix selection. Both schedules use the same root slots and lift cadence. |
| `STRAHLER_PM_CAP_INTERVAL` | Base number of successful ordinary lifts between probes. Accepts decimal 1 through SIZE_MAX/8. Default max(64, ⌊active/8⌋). A productive probe restores the base, an empty probe doubles the interval up to eight times the base. |
| `STRAHLER_PM_CAP_CACHE` | Unset or `off` scans from scratch. `traps` reuses safe-edge counts within a threshold. `buckets` replays bucket snapshots. `incremental` does both. `adaptive` watches a proper prefix on first use, admits it on a repeat, and chooses trap update or rebuild by incident edge counts. Roots qualify immediately. |
| `STRAHLER_PM_CAP_METRICS` | Any set value emits one stderr record per STRPM player pass, including cap-off and empty passes. |
| `STRAHLER_PM_BACKEND` | The existing `scalar` override selects scalar labels. Normal dispatch uses packed labels on eligible hosts. Each probe reads and writes the active representation. |

The scheduler checks after processing the current vertex's predecessors. It seeds from the newest queued vertex, otherwise the current one. A TOP seed is replaced by the first active finite vertex. Probing ends when none remains.

With `hot`, every 16th successful ordinary lift offers its new label as a sample. Finite samples rotate through the proper cutoffs. Each of 16 entries owns a copied native anchor, compared through its cutoff, and the most recent representative vertex. A match adds a hit. A new key occupies the first empty slot or replaces the entry with the fewest hits. Ties go to the lowest slot index.

At a proper slot the scheduler selects the eligible entry with the most hits. It evicts candidates whose representative is inactive, TOP or outside the exact prefix. Selection consumes the hits. After an empty result the entry also waits for two intervening probe slots. A repeat therefore requires fresh activity. When no candidate qualifies, including after table allocation failure, the original seed and cutoff provide exploration. The table lives for one pass and uses at most 16 native label copies. The overflow proof applies to every selected prefix.

## Reading a telemetry record

| Fields | Meaning within one pass |
| --- | --- |
| `player`, `k`, `t`, `depth`, `active`, `base_interval` | Measured Even (0) or Odd (1), effective host parameters, depth, active vertex count and accepted base interval (zero for a pass without a scheduler). |
| `backend` | Actual label representation after dispatch (`scalar` or `simd`), or `none` for an empty pass. |
| `schedule`, `hot_slots`, `sample_stride`, `cooldown` | Requested schedule, table capacity, ordinary lifts per sample opportunity, and intervening probe slots after an empty hot selection. |
| `min_base`, `base_divisor`, `max_backoff`, `root_period` | Default interval floor and active-count divisor, maximum interval multiplier, and slots per root (zero when disabled). |
| `scheduler_samples`, `scheduler_matches`, `scheduler_replacements` | Finite samples admitted, samples matching a resident key, and occupied entries overwritten by new keys. |
| `key_reuses`, `stale_seeds`, `fallbacks`, `hot_failed` | Hot selections of previously selected resident keys, invalid representatives evicted, proper slots served by round-robin under hot, and a table-allocation failure flag. |
| `cutoffs`, `cutoffs_failed` | Sorted triples of cutoff, probe count and productive count for visited levels, including root −1. The sorted array grows with distinct visited cutoffs and has a 64 KiB allocation budget. A single visited cutoff needs one entry at any depth. A dash represents zero probes. The collector checks both totals and the root count. If storage for counts or their output fails, the pass emits `cutoffs_failed=1 cutoffs=unavailable`. The collector keeps the verified result and aggregate counters. |
| `attempts`, `lifts` | Ordinary lift calls and successful ordinary increases. |
| `probes`, `productive`, `jumps` | Scheduled probes including empty attempts, probes advancing at least one vertex, and total vertex advances by probes. |
| `root_probes`, `root_jumps`, `finite_jumps`, `top_jumps` | Probes at −1, vertex advances at −1, and advances by destination type across all cutoffs. Subtract root jumps from total jumps to count proper-prefix advances. |
| `probe_edges`, `maintenance_edges`, `trap_scans` | CSR edge occurrences inspected by the probe including maintenance and propagation, the snapshot-maintenance subset, and the outgoing scans initializing trap safe counts. Debug verifier scans are outside these counters. |
| `bucket_scans`, `refresh_vertices`, `signature_tests`, `index_updates` | Active vertices scanned on full bucket scans or snapshot builds, changed destinations replayed on hits, native anchor comparisons, and journal updates. |
| `cache_hits`, `cache_rebuilds`, `admissions`, `bypasses`, `skipped` | Valid anchor hits, full snapshot constructions, lazy slot-storage allocations, cold adaptive proper-prefix scans, and unchanged hits reusing a previous empty answer. |
| `trap_updates`, `trap_rebuilds` | Decremental trap refinements and full safe-count initializations, including the first round at each threshold. |
| `alloc_failures`, `budget_refused` | Failed probe or scheduler allocations and an independent 0/1 flag for refusal by the snapshot size budget. The collector sums the flags to count refused passes. |
| `base_scratch_failed` | A 0/1 flag for a base allocation failure that disabled probing. Cache allocation failures preserve the schedule. A hot-table failure sets `hot_failed` and selects round-robin for that pass. |

For timing, build the optional `pm-cap-manifest` Meson target alongside the release CLI with `-Db_ndebug=true`. The sidecar records the compile commands for the objects linked into the CLI, their final optimization flags, the link command, LTO and instrumentation settings, and the effective snapshot verifier. Ordinary timings require fully classified compile and link arguments, an optimized, uninstrumented build, and a disabled verifier. Response files and other unclassified arguments require the recorded `--allow-debug` override. The sidecar lists those arguments by output and stores the content and SHA-256 of readable response files referenced directly by the raw compile and link commands. References inside those files are not followed. Every arm executes the same private copy verified against the sidecar. The worker verifies the fixture and winner-reference bytes it consumes.

Ratios require two verified solves with matching host and backend sequences, partitions and reported rounds, and no allocation or budget fallback in either arm. Use `--schedules round-robin hot` to measure both policies with one shared off arm. Within a schedule, cache comparisons also check ordinary work, cutoff counts and jumps per pass. Missing cutoff detail leaves the cache speedup undetermined. Across schedules, the runner compares host sequence, backend, partition and rounds. A timeout in the cap-off arm leaves the same-mode cache comparison available. [Matched experiment notebook](../jupyter-examples/12-cap-overflow-cabp-nester.ipynb)

## Results

Uncached proper-prefix probes sped up fixed-host PM on Nester-4 and brought fixed-host Nester-5 within 60 s. Ordinary PM+iter remained faster on the paired Nester-4 and Nester-5 monotone-tab searches.

### Recordings and limits

| Compact recording (one JSON per name) | Release solver and runner commit | Repeats per arm |
| --- | --- | ---: |
| `frontier`, `main`, `cache-ablation`, `nester5-fixed`, `nester4-fixed`, `cabp-fixed` | `8b5d60e769a07f688d52c39c1840e02f8f2030d3` | 1 |
| `rep-nester5-fixed`, `rep-nester4-fixed`, `rep-nester34-pm` | `8b5d60e769a07f688d52c39c1840e02f8f2030d3` | 3 |
| `diag-nester5-fixed-300s` **(300-second diagnostic)** | `8b5d60e769a07f688d52c39c1840e02f8f2030d3` | 1 |
| `hot-monotone-tab`, `hot-nester4-fixed`, `hot-nester5-fixed` | `64501a940bfa14884da610985133fca59943e414` | 1 |
| `matched-nester` (PM+iter, monotone-tab) | `ebfd2c283677b17476d490f75b380ba7f2c52155` | 3 |

The base was corrected PR #46 at `ada22a51a9fa72e97813680c77cf935c9dc03e19`. The first ten recordings used `build-bench`, which had only round-robin scheduling. The three one-repeat schedule comparisons used `build-bench-hot`. The fresh matrix used `build-cap` after the sparse-telemetry fix. With the CLI version held constant, the ordinary path matched `8b5d60e` byte for byte in 504 stdout/stderr comparisons at scheduler heads `64501a9`, `2a7bcd0` and `ebfd2c2`. In 270 probe-enabled comparisons, round-robin JSON and every pre-existing stderr field also matched byte for byte. Unset and explicit round-robin produced identical complete stderr. Each timing comparison below uses arms from a single recording.

All runs used Clang 21.1.8, Meson 1.8.5, x86-64 Linux on an Intel Core i3-8100T, Python 3.14.8 and ijson 3.6.0. The release PM kernel used `-O3 -DNDEBUG` with LTO, instrumentation and the snapshot verifier disabled. The worker requested SIMD, recorded actual dispatch per pass, checked the native certificate and compared winners with the independent reference. Each run had one worker, a 60 s deadline and a 2 GiB address-space limit, apart from the explicitly labelled 300 s diagnostic. Wall time includes loading, native execution, JSON reduction and validation. The compact files retain native CLI time and peak RSS separately. Repeated speedups are medians of within-repeat ratios. Ranges are the observed minimum and maximum. [Recorded tables](../jupyter-examples/12-cap-overflow-cabp-nester.ipynb)

### Solve coverage

In `main`, cap-off solved 32 of 44 game/backend/order combinations across 11 games. With either cache setting, prefix solved 30 and combined solved 29. Root solved 28 uncached and 29 with adaptive caching. All other runs timed out. No probe arm added a game within the search limits. Nester-6 and Nester-7 timed out throughout. The following cap-off solves lost coverage on at least one probe arm.

| Game | Backend and order | Arms reaching the deadline |
| --- | --- | --- |
| CABP branching data=2 | PM / table | Root with either cache |
| CABP branching data=4 | PM / monotone-tab | All six probe arms |
| CABP branching data=4 | PM+iter / monotone-tab | Root and combined with either cache |
| Nester-5 | PM+iter / table | Prefix and combined with either cache, and uncached root |

Fixed-host PM answered a different question. On Nester-5 at (5,3), prefix and combined finished inside 60 s in every repeat, while off and root timed out. The ordinary iterative search already solved this game. On CABP at (3,1), all seven arms returned the same verified partial partition for each game, with 858,433 vertices unresolved on branching data=2 and 326,001 on strong data=4.

### Matched PM+iter / monotone-tab matrix

Median end-to-end seconds over three repetitions on the final release solver. All 78 workers solved and passed both verification checks, reaching (4,3) on Nester-4 and (5,3) on Nester-5. Each repeat shared one cap-off baseline across schedules. Root-only selection uses the same root slots under both schedule settings.

| Mode | Cache | Nester-4 round-robin | Nester-4 hot | Nester-5 round-robin | Nester-5 hot |
| --- | --- | ---: | ---: | ---: | ---: |
| off | off | 0.882 | shared | 10.594 | shared |
| root | off | 1.751 | 1.753 | 23.305 | 23.258 |
| root | adaptive | 1.148 | 1.145 | 13.445 | 13.353 |
| prefix | off | 1.566 | 1.778 | 18.100 | 20.996 |
| prefix | adaptive | 1.626 | 1.841 | 19.071 | 21.628 |
| all | off | 1.702 | 1.958 | 19.487 | 22.152 |
| all | adaptive | 1.559 | 1.747 | 18.161 | 20.166 |

### Proper-subtree overflow

At fixed Nester-4 (4,3), uncached round-robin prefix reduced median wall time from 2.936 to 1.792 s, a median matched speedup of 1.641×. It made 67,289 finite jumps, zero TOP jumps, and reduced ordinary lifts from 24.79M to 7.61M. At fixed Nester-5 (5,3), the same arm finished in 30.862 s [30.690, 30.993] with 638,057 finite jumps and zero TOP jumps. The three cap-off timeouts yield no 60 s speedup ratio. In the separate **300 s diagnostic**, off took 83.273 s and prefix took 30.989 s, a 2.687× speedup within that diagnostic alone.

With PM search and no iterative shaving, repeated uncached prefix speedups on monotone-tab were 1.270× on Nester-3 and 1.190× on Nester-4. With table order those ratios were 0.907× and 1.067×. Search policy matters even on the same game.

### Root detection

At fixed Nester-4, uncached root made 6,120 TOP jumps and took 5.663 s, versus 2.936 s cap-off. Adaptive root took 3.097 s. Combining proper and root probes took 2.192 s uncached and 2.056 s with adaptive caching. At fixed Nester-5, neither root arm finished within 60 s, while combined took 36.912 and 34.712 s respectively. In both fixed-host wins the fastest arm used proper prefixes alone. With PM+iter / monotone-tab, adaptive root beat uncached proper-prefix probing on both games (1.148 vs 1.566 s and 13.445 vs 18.100 s under round-robin). It still took longer than cap-off (0.882 and 10.594 s). The mode ablation measures the whole policy, including changes to probe selection and subsequent lifts.

### Caching

On the repeated fixed-host runs, adaptive caching gave median uncached/cached ratios of 0.977× and 0.973× for prefix on Nester-4 and Nester-5. For combined probes it improved time by factors of 1.072× and 1.070×. For Nester-4 root it reduced probe edges from 106.87M to 1.67M and sped up the root arm by 1.829×, which still left it slower than cap-off. Within each checked schedule, cached and uncached runs agreed on ordinary lift work, probe counts and destination jumps. Probe-edge counts differ by design because caching can avoid rescanning edges. In the five-policy single-run ablation on Nester-5 PM+iter, prefix took 17.586 s uncached, 17.628 s with traps, 24.028 s with buckets, 24.026 s incremental and 18.617 s adaptive. Cap-off took 10.541 s.

### Hot-prefix scheduling

In the one-repeat scheduler recordings, hot lost all 16 Nester comparisons. On fixed Nester-5 prefix/off it reduced lifts by 14.2% but increased probe edges by 76.7% and time from 31.469 to 43.598 s. On CABP branching data=2 PM+iter, hot won three of four comparisons with round-robin by 0.199–0.420 s. Cap-off was fastest at 15.641 s. A single repetition gives no estimate of variation for those CABP differences.

In the fresh matrix, all 24 matched Nester comparisons that exercised proper-prefix selection favored round-robin (two games, two probe modes, two caches, three repeats). For uncached prefix, median round-robin/hot ratios were 0.875× on Nester-4 and 0.861× on Nester-5. For combined/adaptive they were 0.891× and 0.902×. These measurements give no performance basis for further work on this hot-prefix policy.

**Recommendation.** Keep every probe, cache and scheduling experiment opt-in. For fixed PM on Nester-4 (4,3) and Nester-5 (5,3), use uncached `prefix` with `round-robin` at the tested default interval. Cap-off was fastest on both games in the repeated PM+iter / monotone-tab matrix.

### Reproduction

Build at the recording's source commit in its own checkout. Use the study header for its exact game IDs (the keys of `fixtures`), orders, backends, modes, caches, schedules, repetitions, fixed pair and time limit. The pre-scheduler runner takes no schedule argument. The following commands reproduce the final Nester matrix, serially, from the repository root in an environment with the notebook dependencies.

```sh
scope() { systemd-run --user --scope -p MemoryMax=5G -p MemorySwapMax=0 "$@"; }
export CC=clang CXX=clang++
scope meson setup build-cap --buildtype=release -Db_ndebug=true -Dlenstree=disabled
scope meson compile -C build-cap -j1 pg2pmdot pm-cap-manifest
scope python jupyter-examples/cap_overflow_bench.py --build-dir build-cap \
  --families nester --games Nester-4 Nester-5 --backends PM+iter --orders monotone-tab \
  --modes off prefix root all --caches off adaptive --schedules round-robin hot \
  --seconds 60 --memory-gib 2 --repeats 3 --output ~/scratch/matched-nester.json
```

For example, at `8b5d60e` reproduce the repeated fixed Nester-4 study with `--games Nester-4 --pair 4 3 --backends PM --modes off prefix root all --caches off adaptive --repeats 3` and the same 60 s / 2 GiB limits. At `64501a9`, the fixed hot comparison uses the same game and pair with `--modes off prefix all --schedules round-robin hot --repeats 1`. Use a separate raw output for every study. From the evidence checkout, reduce each raw file and open notebook 12 in `jupyter-examples`.

```sh
python jupyter-examples/cap_overflow_evidence.py ~/scratch/matched-nester.json \
  jupyter-examples/cap-overflow/matched-nester.json
```

Each compact file contains its raw recording SHA-256, build manifest SHA-256, executable digest, compiler, runner and worker identities, limits, machines, fixture and reference hashes. Its column names describe each run. The host-sequence index retains the player, host, active count and dispatched backend for every completed pass. Null measurements indicate unavailable observations. Conversion validates the raw comparisons before dropping per-pass detail. [Compact recordings](../jupyter-examples/cap-overflow/)
