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
| `STRAHLER_PM_CAP_INTERVAL` | Base number of successful ordinary lifts between probes. Accepts decimal 1 through SIZE_MAX/8. Default max(64, ⌊active/8⌋). A productive probe restores the base, an empty probe doubles the interval up to eight times the base. |
| `STRAHLER_PM_CAP_CACHE` | Unset or `off` scans from scratch. `traps` reuses safe-edge counts within a threshold. `buckets` replays bucket snapshots. `incremental` does both. `adaptive` watches a proper prefix on first use, admits it on a repeat, and chooses trap update or rebuild by incident edge counts. Roots qualify immediately. |
| `STRAHLER_PM_CAP_METRICS` | Any set value emits one stderr record per STRPM player pass, including cap-off and empty passes. |
| `STRAHLER_PM_BACKEND` | The existing `scalar` override selects scalar labels. Normal dispatch uses packed labels on eligible hosts. Each probe reads and writes the active representation. |

The scheduler checks after processing the current vertex's predecessors. It seeds from the newest queued vertex, otherwise the current one. A TOP seed is replaced by the first active finite vertex. Probing ends when none remains.

## Reading a telemetry record

| Fields | Meaning within one pass |
| --- | --- |
| `player`, `k`, `t`, `depth`, `active`, `base_interval` | Measured Even (0) or Odd (1), effective host parameters, depth, active vertex count and accepted base interval (zero for a pass without a scheduler). |
| `backend` | Actual label representation after dispatch (`scalar` or `simd`), or `none` for an empty pass. |
| `attempts`, `lifts` | Ordinary lift calls and successful ordinary increases. |
| `probes`, `productive`, `jumps` | Scheduled probes including empty attempts, probes advancing at least one vertex, and total vertex advances by probes. |
| `root_probes`, `root_jumps`, `finite_jumps`, `top_jumps` | Probes at −1, vertex advances at −1, and advances by destination type across all cutoffs. Subtract root jumps from total jumps to count proper-prefix advances. |
| `probe_edges`, `maintenance_edges`, `trap_scans` | CSR edge occurrences inspected by the probe including maintenance and propagation, the snapshot-maintenance subset, and the outgoing scans initializing trap safe counts. Debug verifier scans are outside these counters. |
| `bucket_scans`, `refresh_vertices`, `signature_tests`, `index_updates` | Active vertices scanned on full bucket scans or snapshot builds, changed destinations replayed on hits, native anchor comparisons, and journal updates. |
| `cache_hits`, `cache_rebuilds`, `admissions`, `bypasses`, `skipped` | Valid anchor hits, full snapshot constructions, lazy slot-storage allocations, cold adaptive proper-prefix scans, and unchanged hits reusing a previous empty answer. |
| `trap_updates`, `trap_rebuilds` | Decremental trap refinements and full safe-count initializations, including the first round at each threshold. |
| `alloc_failures`, `budget_refused` | Failed scratch/cache allocations and an independent 0/1 flag for refusal by the snapshot size budget. The collector sums the flags to count refused passes. |
| `base_scratch_failed` | A 0/1 flag for a base allocation failure that disabled probing. Optional allocation failures leave this flag clear and must preserve the schedule. |

For timing, build the optional `pm-cap-manifest` Meson target alongside the release CLI with `-Db_ndebug=true`. The sidecar records the compile commands for the objects linked into the CLI, their final optimization flags, the link command, LTO and instrumentation settings, and the effective snapshot verifier. Ordinary timings require fully classified compile and link arguments, an optimized, uninstrumented build, and a disabled verifier. Response files and other unclassified arguments require the recorded `--allow-debug` override. The sidecar lists those arguments by output and stores the content and SHA-256 of readable response files referenced directly by the raw compile and link commands. References inside those files are not followed. Every arm executes the same private copy verified against the sidecar. The worker verifies the fixture and winner-reference bytes it consumes.

Ratios require two verified solves with matching host and backend sequences, partitions and reported rounds, and no allocation or budget fallback in either arm. Cache comparisons check ordinary work and jumps independently on each pass. A timeout in the cap-off arm leaves the same-mode cache comparison available. [Matched experiment notebook](../jupyter-examples/12-cap-overflow-cabp-nester.ipynb)
