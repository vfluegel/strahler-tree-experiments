# SIMD work review

Against `0a3509c`, the release binaries reproduced the sampled solver outputs and counters. PM on CABP used 33% fewer user cycles in my rerun, and AD on rladdergame_300 used 19% fewer. Two PM issues need fixes before the series lands. Optional SIMD storage can turn a successful scalar fallback into an allocation failure, and the sparse-priority sort costs 3.5× as many cycles on a three-vertex pass.

## Findings

1. **Allocate the required PM worklist before optional SIMD storage.** [The packed allocation](src/pm_lift.c:377) now precedes the [queue, dirty set and local predecessor allocation](src/pm_lift.c:399). The old code acquired required storage first. I reproduced the failure with an uncached `pm_lift` call on 128 active vertices with 32 duplicate self-edges each, `k=2,t=1`, and a 42,000-byte cap on live solver allocations. The baseline declined the 7,168-byte packed allocation, fell back to scalar and completed with 448 lifts and 4,224 attempts. The worktree accepted the packed allocation and then failed the required 32,768-byte predecessor allocation. Forcing scalar completed with the baseline counters. Keep the early all-TOP paths, acquire the worklist for passes that will sweep, then attempt packing. Keep the backend diagnostic in its existing position relative to the all-seeded return. This also covers the cached path's deferred queue and dirty set. A temporary build with that ordering completed the capped run through scalar with the baseline counters. Allocation harness

2. **Give tiny sparse-priority games a short sort.** [The radix path](src/pm_lift.c:117) clears and prefixes 256 buckets per byte even at three vertices. In 300,000 repeated calls to the uncached all-TOP pass, three self-loop vertices with priorities spanning four bytes took **216 → 756 cycles** and **741 → 3,197 instructions per vertex per pass**. At 65 vertices the same sparse fixture took **165 → 134 cycles** and **467 → 339 instructions per vertex per pass**. Three vertices with dense priorities took **217 → 154 cycles**. Use stable insertion sort for the tiny sparse case and seed only the first input array for radix, since the first scatter writes every destination slot. A temporary insertion-sort cutoff at eight brought the three-vertex case to 156 cycles and 523 instructions per vertex per pass. The crossover around the cutoff remains unmeasured. The dense counting sort is worth keeping. Pass benchmark harness

## Order, buffers and portability

- **PM order.** The count path has at most `vertex_count` buckets. Both sort paths preserve increasing vertex index within each priority, so reversing the result reproduces the old initial sweep. The predecessor builder uses the same backward fill from the same successor CSR and preserves the order of duplicate edges, self-loops and edges incident to inactive vertices. The same active-set checks and LIFO worklist still determine attempts. PM rejects raw lifting priorities at or above `INT_MAX` as before. Below that limit the radix shifts stay within the unsigned type, and the change leaves the capacity and `k,t` arithmetic alone.
- **PM ownership.** The command constructs the cache after preprocessing and frees it once in cleanup. Its `PGGame` borrows the array for the solve, including when a library call supplies the original game. Each `PMResult` owns its copied order. An uncached lift owns its predecessor storage and frees it on success or failure. The command restores `errno` around a failed cache construction. Nothing in a pass mutates the shared array, so it remains valid while the active set shrinks. The cache keeps 17.89 MiB live on CABP according to the handoff. Its measured reuse benefit is modest enough to keep the owner and lifetime explicit.
- **AD words.** Every reachability backend writes bytes of 0 or 1. Within each eight-byte group the product terms have distinct bit positions, and the high byte takes exactly the low bit of each lane. I checked all 256 masks. The full-word path reads only complete 64-byte spans and masks out inactive vertices. The tail reads only set bits from the active set, whose padding is clear. Each word of `invalid` is assigned before use. Clearing the low set bit after each lift yields the same ascending order from the same round snapshot. The single-lift selector, attractor count and trace stop checks are preserved.
- **Set operations and ISA.** The three inlined functions retain their bounds checks and bit operations. The release archive still defines `pg_set_add`, `pg_set_remove`, `pg_set_contains` and `pg_set_next`. GCC emits zero-guarded `rep bsf` encodings that disassemble as `tzcnt` and execute as `bsf` on older x86. The full AD word pack uses scalar loads and multiplies. Under QEMU with SSE3, POPCNT and AVX disabled, PM reported its SSE2 SIMD path and AD exercised the portable packed path on a 65-vertex fixture. The scalar assembly adds no ISA requirement, and the existing AVX2 and NEON dispatch code is untouched.
- **Scope.** The changes are in set operations, lift worklists and graph order storage. The command change owns the PM buffer after preprocessing and before solving. `pm_solve.c`, the AD search implementation and command-line `--search` handling are untouched.

## Measurements

Intel Core i7-11850H, GCC 16.2.1, portable x86-64 release builds. I ran two trials per binary in base/worktree/worktree/base order on CPU 6. The supplied baseline and fresh worktree matched stdout, stderr and exit status on all five workloads. Each row gives the median of the two trials per binary and divides whole-process counters by the original vertex count.

| Workload | User cycles, billions | Cycles per input vertex | Instructions per input vertex |
| --- | ---: | ---: | ---: |
| CABP PM | 23.76 → 15.83 | 27,143 → 18,091 | 55,282 → 34,420 |
| rladdergame_300 PM | 36.27 → 34.04 | 7.80M → 7.32M | 30.60M → 29.08M |
| rladdergame_300 AD | 84.85 → 68.36 | 18.25M → 14.70M | 37.66M → 29.29M |
| CABP AD | 33.01 → 28.46 | 37,718 → 32,515 | 60,102 → 48,567 |
| CABP AD-sym | 69.38 → 59.65 | 79,261 → 68,146 | 119,017 → 96,280 |

The equivalent work denominators are 615 → 410 cycles and 1,252 → 780 instructions per recorded PM attempt on CABP, and 283 → 228 cycles and 584 → 455 instructions per AD lift on rladdergame_300. CABP AD retired essentially the same instruction counts as the handoff. Its cycles fell 14% in my pairs and rose 1.3% in the handoff median, so the instruction reduction is the more reproducible result. The benchmark rerun measured hardware counters. The RSS and page-fault figures come from the handoff.

I also relinked two temporary variants against the fresh release libraries. Enabling command-level cache construction in an otherwise identical CABP PM build took **16.17 → 15.54 billion cycles** and **30.91 → 30.13 billion instructions**, equivalent to **18,472 → 17,760 cycles per input vertex**. Enabling the AD word scan while retaining the final inlined set operations took **3.44 → 2.77 billion cycles** and **7.01 → 5.61 billion instructions** on rladdergame_100, equivalent to **2.22M → 1.79M cycles per input vertex**. Both pairs had identical solver outputs. Raw whole-program counters · PM ladder counters · Raw isolated counters

The baseline CABP PM profile spent 8.14% of cycles in `compare_vertices` and 5.03% in `msort_with_tmp`. The fresh CABP profile put 58.30% in `strpm_simd_lift` and sampled each of the new order helpers at 0.10%. The fresh AD ladder-100 profile put 59.05% in `lift_block_avx2`, 17.52% in `ad_reach_compute` and 1.06% in `pg_set_next`. The AD object has eight load/multiply sequences per full word and no per-vertex call to `pg_set_next` in the round lift loop. [Baseline profile](results-simd/profile-before.txt) · Fresh PM profile · Fresh AD profile

The release commands used `taskset -c 6 perf stat -e cycles:u,instructions:u -- timeout 120` followed by the binary and the flags below. PM used `STRAHLER_PM_BACKEND=simd`. AD used `STRAHLER_AD_BACKEND=auto`. The tiny-pass harness used CPU 4 with the same events.

```text
pg2pmdot --algorithm=strahler --iter-shave --search=skip-chain-tab --format=stats INPUT
pg2adot --algorithm=lifting --iter-shave --search=skip-chain-tab --format=stats --max-host-leaves=18446744073709551615 INPUT
pg2adot --algorithm=lifting-sym --iter-shave --search=skip-chain-tab --format=stats --max-host-leaves=18446744073709551615 INPUT
```

## Verification

- Fresh release and default debug builds used Ninja at `-j2`. The debug suite with `MALLOC_PERTURB_=0` gave 420 passes, 48 expected failures and one skipped Oink oracle. The requested heatmap pytest gave 35 passes and 15 skips with default lookup and 50 passes with the fresh release build selected.
- The 32-game differential run against the supplied base passed all 2,336 comparisons. I also compared raw stderr, stdout and exit status on both forced backends, sampling rladdergame_100 in stats and JSON, jgame_50_100 in PM and AD stats, and `strahler_two.pg` in DOT and both AD trace modes. Only the version stamp differed. Relinking just the command objects to the same stamp reproduced all 18 ladder and small-game comparisons byte for byte, including trace files. The jgame_50_100 AD-sym timeout comes from the handoff.
- Another 140 exact comparisons covered one-vertex and self-loop games, empty input, 7/8/9 and 63/64/65 and 127/128/129 vertices, initially shaved vertices, sparse input priorities through `INT_MAX-1` and `UINT64_MAX`, and clamped or rejected fixed parameters. Empty input was rejected consistently. Direct PM calls also agreed on the order with even self-loops up to uncompressed `INT_MAX-1`, rejection at `UINT64_MAX`, and `k,t` at their arithmetic limits on an empty domain. I stopped a separate probe with odd self-loops at a similar depth during the baseline run. The debug tests exercised empty residual domains and single-lift AD scheduling. Identity run · Same-stamp run
- Clang 22 with `-Werror` and ASan/UBSan passed six targeted tests, including the solver fuzz corpus replay and differential suite. A short solver fuzz run completed 137 executions in 17 seconds with no sanitizer finding. LeakSanitizer was disabled. Valgrind with leak checking passed on the bitsets, cached PM command and AD ladder 100. Fuzz log
- Clang 22 `-Wpadded` gave the same warnings on the changed translation units and the base. Clang-tidy 22 debug still reports the base `errno` diagnostic. A release-only check also reports the base analyzer warnings on AD `occupied` and the PM queue. The targeted checks added no diagnostic relative to the baseline. Clang-tidy 18 and macOS arm64 runtime tests were unavailable.

## Verdict

- **Inline bit membership, add and remove — accept.** Hot callers lose the calls and the archive keeps the original symbols.
- **Stable PM order and deferred worklist setup — accept with the fix described.** Allocate required storage before packing and use a short stable sort for tiny sparse games.
- **Share PM vertex and predecessor order — accept with the fix described.** CABP saves 3.9% of cycles in isolation, with the cached queue and dirty set also needing priority over optional packing.
- **AD invalid-word formation and scan — accept.** The measured gain survives with the final bitset code and the scan preserves the round order.
- **Inline `pg_set_next` — reject.** The AD word scan removes the hot calls, and the remaining CABP cycle pairs disagree on direction while text grows.
- **Combine AD tree position test and skip lookup — reject.** The CABP test saved essentially no instructions and took more cycles.
- **Keep padded reachability lanes initialized across snapshots — reject.** The faster trials tied and retired the same number of instructions.
