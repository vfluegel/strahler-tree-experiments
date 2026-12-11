# SIMD and memory layout results

## 1. Summary

The optimization round on `exp/simd-layout` kept ten solver changes over `0a3509c`. They inline three bitset operations, build and reuse stable PM lift order, scan AD invalid vertices a word at a time, and reduce work in the packed PM and AVX2 AD kernels. The eleventh commit registers AD-sym skip-chain-tab for the heat-map gate.

The solver gate passed for `bf657fc`. On every game both builds solved, they agreed on each player’s win count, the winner at the start vertex, and the final `(k,t)` pair. No slowdown exceeded both thresholds. The only lost solve in the raw tally came from a SYNTCOMP input whose converter exhausted its 2 GiB budget before PM ran. Successful reruns produced the same game on both builds, and PM solved it on both. The candidate gained two PM solves and one AD solve, all on SYNTCOMP.

On common solves, PM summed to 0.694× base time on Keiren and 0.534× on SYNTCOMP. AD and AD-sym summed to 0.655–0.817× across the two sets. The median per-game ratios ranged from 0.979 to 0.999. In the separate three-pair timings, median time fell by 18.8% for CABP PM, 33.4% for CABP AD, and 22.5% for compact Nester-7 PM.

## 2. Method

The memory-work writer followed the Biere-style persona, measuring order construction, storage, and locality. The SIMD-work writer followed the Lemire-style persona, using profiles and assembly to guide changes and measuring user-space cycles and retired instructions. Each reviewed the other series against the same base. The memory reviewer checked SIMD bounds, fallback coverage, and kernel equivalence. The SIMD reviewer checked allocation order, stable lift order, and small-input costs. [Memory persona](../strahler-tree-experiments/.cache/codex/personas/biere.md) · [SIMD persona](../strahler-tree-experiments/.cache/codex/personas/lemire.md) · [Memory review](../strahler-tree-experiments/.cache/codex/simd-results/REVIEW-biere.md) · [SIMD review](../strahler-tree-experiments/.cache/codex/simd-results/REVIEW-lemire.md)

The output contract covered winners, certificates, DOT and JSON, trace replay, and the lift, attempt, and round counters. Each writer compared exit status and raw stdout and stderr with the base on the four cached games. Each final stats rerun matched in all 22 completed pairs, covering scalar and accelerated dispatch. Both builds timed out at 120 s on AD-sym for `jgame_50_100` in both modes. JSON, DOT, and AD trace fixture checks also matched with common version stamps where the formats embed the build description. The writers checked lift order and scalar/accelerated parity with targeted and generated cases. [Memory report](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-biere.md) · [SIMD report](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-lemire.md)

The regression gate used fixed samples of 200 Keiren and 150 SYNTCOMP 2026 games, ranked by SHA-256 of the game path. Both builds ran the same games with a 60 s solver limit, two jobs, and a 2 GiB memory cap. All three commands used `--iter-shave --search=skip-chain-tab --format=stats`. AD and AD-sym set `--max-host-leaves=18446744073709551615`, and PM requested SIMD. The gate required both builds to agree on the winner counts and the winner at the start vertex. A lost solve or a common solve more than 10% and 0.5 s slower also failed the gate. The median candidate/base time ratio should be below 1. The gate also tracked final `(k,t)` endpoints. Separate CABP and Nester-7 runs alternated base and candidate three times per workload, recorded elapsed time and peak RSS, and compared the stats bytes in each pair. [Gate summaries](../strahler-tree-experiments/.cache/codex/simd-results/)

## 3. Profile before and after

The before column uses the supplied release profile at `0a3509c`. The after column uses a local release build of HEAD (`a5bdf81`) with symbols. Each run recorded `cycles:u` without call graphs, with a 120 s timeout, `STRAHLER_PM_BACKEND=simd`, and default AD dispatch. The table shows the five highest-ranked functions and their percentages of recorded user-space cycles for each run. These percentages describe where time was spent within a run. Raw perf recordings were kept locally and are not committed.

| Workload | Before, `0a3509c` | After, `a5bdf81` |
| --- | --- | --- |
| `rladdergame_300` PM | `strpm_simd_lift` 81.54%<br>`pg_set_contains` 5.22%<br>`lift` 5.17%<br>`__popcountdi2` 3.36%<br>`lift_vertex` 1.50% | `strpm_simd_lift` 81.70%<br>`lift` 9.30%<br>`successor` 6.24%<br>`lift_vertex` 2.34%<br>`pg_subgame_is_total` 0.17% |
| CABP PM | `strpm_simd_lift` 40.58%<br>`lift` 12.11%<br>`__memmove_evex_unaligned_erms` 8.88%<br>`compare_vertices` 8.14%<br>`pg_set_contains` 6.32% | `strpm_simd_lift` 46.79%<br>`lift` 13.34%<br>`successor` 11.40%<br>`pg_subgame_is_total` 6.39%<br>`pg_attractor_through` 3.33% |
| `rladdergame_300` AD | `lift_block_avx2` 47.50%<br>`ad_reach_compute` 15.98%<br>`pg_set_next` 12.05%<br>`run` 9.04%<br>`lift` 4.27% | `lift_block_avx2` 50.09%<br>`ad_reach_compute` 22.74%<br>`lift` 9.38%<br>`install_rank` 6.31%<br>`ad_lift_tree_first_compatible` 4.55% |
| `jgame_50_100` AD | `lift_block_avx2` 41.06%<br>`pg_set_next` 17.77%<br>`ad_reach_compute` 17.17%<br>`run` 11.54%<br>`lift` 2.55% | `lift_block_avx2` 36.99%<br>`ad_reach_compute` 30.27%<br>`pg_set_next` 7.06%<br>`lift` 6.14%<br>`ad_lift_verify` 4.80% |
| CABP AD | `lift_block_avx2` 36.40%<br>`ad_reach_compute` 16.96%<br>`pg_set_next` 10.00%<br>`run` 6.28%<br>`pg_set_contains` 4.54% | `lift_block_avx2` 26.42%<br>`ad_reach_compute` 23.91%<br>`pg_attractor_through` 6.40%<br>`pg_subgame_is_total` 6.08%<br>`pg_set_next` 4.88% |
| CABP AD-sym | `lift_block_avx2` 39.79%<br>`ad_reach_compute` 17.79%<br>`pg_set_next` 8.92%<br>`run` 5.99%<br>`pg_set_contains` 3.63% | `lift_block_avx2` 29.16%<br>`ad_reach_compute` 25.18%<br>`pg_attractor_through` 4.90%<br>`pg_subgame_is_total` 4.62%<br>`pg_set_next` 4.50% |
| `rladdergame_300` AD-sym | `lift_block_avx2` 18.30%<br>`pg_set_next` 15.66%<br>`pg_set_contains` 13.31%<br>`is_ad` 7.78%<br>`ad_reach_compute` 6.19% | `lift_block_avx2` 16.16%<br>`pg_set_next` 15.39%<br>`pg_subgame_is_total` 13.05%<br>`is_ad` 9.96%<br>`pg_attractor_through` 8.58% |

All seven after runs exited successfully. Perf reported 15K–99K samples per run and zero lost samples. On CABP PM, `compare_vertices` disappeared from the profile and `msort_with_tmp.part.0` fell from 5.03% to 0.39%. The new order helpers `order_vertices` and `order_predecessors` accounted for 0.12% and 0.10%. On `rladdergame_300` PM, `__popcountdi2` went from 3.36% to a rounded 0.00%. On `rladdergame_300` AD, `pg_set_next` fell from 12.05% to 0.69%, and on `jgame_50_100` AD it fell from 17.77% to 7.06%. The AVX2 block lift and reachability computation remain among the largest AD costs.

## 4. Ideas tried

### Kept

The rows follow commit order. Cycle and retired-instruction counts are in billions for the full solver invocation unless stated otherwise. The writer measurements compare each variant with its own immediate reference. The measurements span different intermediate builds and should be read individually. [Memory report](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-biere.md) · [SIMD report](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-lemire.md)

| Commit | Change | Measured effect |
| --- | --- | --- |
| `166a6fb` | Inline bitset membership, insertion, and removal. Retain the external symbols. | CABP PM went from 28.47 to 26.46 cycles and from 48.39 to 45.53 instructions in the commit measurement. The writer's isolated pair had 23.99 → 23.12 cycles and 6.28 → 6.06 s. |
| `e402fd2` | Use stable counting, radix, or tiny sparse insertion sort for PM vertex order. Reuse the queue as scratch and defer sweep storage on all-TOP passes. | CABP PM went from 26.46 to 19.51 cycles and from 45.53 to 30.84 instructions in the commit measurement. The writer's isolated pair had 23.12 → 18.56 cycles and 6.06 → 4.59 s. The old 16-byte sort records occupied 13.36 MiB on CABP. |
| `4bbe7d3` | Reuse immutable vertex order and ordered predecessor spans across PM command passes. | CABP PM went from 19.51 to 15.41 cycles and from 30.84 to 30.15 instructions in the commit measurement. The reviewer's cache-only pair had 16.17 → 15.54 cycles. The writer's pair with experimental `pg_set_next` inlining had 4.79 → 4.47 s. The shared array occupies 17.89 MiB on CABP. |
| `688976b` | Form the AD invalid set from reachability bytes a word at a time and visit its set bits in ascending order. | AD on `rladdergame_100` went from 3.45 to 2.76 cycles and from 7.01 to 5.61 instructions in the commit measurement. On `rladdergame_300` the writer measured 82.92 → 67.30 cycles, 163.12 → 135.54 instructions, and 20.30 → 16.99 s with experimental `pg_set_next` inlining in both builds. |
| `616d74b` | Use contiguous-mask arithmetic for packed PM carry and append, removing the scalar population-count calls there. | PM on `rladdergame_300` went from 142.26 to 139.71 instructions. Cycles were 36.53 → 36.38, within run variation. |
| `2f79156` | Keep the first differing PM lane in a mask and test the corresponding win bit. | PM on `rladdergame_300` went from 36.38 to 34.42 cycles and from 139.71 to 135.83 instructions. |
| `ffd46aa` | Count only the low byte of each packed PM mask and sum the counts for truncation. | PM on `rladdergame_300` went from 34.37 to 33.28 cycles and from 135.83 to 133.49 instructions. |
| `eb27c3d` | Defer the full current-label load until after scanning PM successors. | On `rladdergame_300`, instructions went from 133.49 to 130.96 and cycles were within run variation. With the one-string path in both builds, cycles went from 25.75 to 24.62 and instructions from 106.52 to 103.15. |
| `88301ba` | Use a shared one-string PM successor for `k == 2`. | PM on `rladdergame_300` went from 33.24 to 24.49 cycles and from 130.96 to 103.15 instructions. |
| `bf657fc` | Skip settled AVX2 AD blocks before gathering and bypass owner reduction for degree one. Complement owner keys to use one signed maximum for higher degrees. | AD on `rladdergame_300` went from 84.85 to 69.34 cycles and from 175.08 to 166.65 instructions. Degree-one vertices accounted for 71.0% of the raw ladder input and 70.4% of CABP. |
| `a5bdf81` | Register `lifting-sym-skip-chain-tab+iter` in the heat-map collector with the existing stats parser and replay checks. This commit changes the collector and its test. | Adds one native stats round-trip case, bringing the release-backed heat-map suite to 51 passing tests at HEAD. The registered command supplied 171 common AD-sym solves on Keiren and 115 on SYNTCOMP. |

The SIMD review reproduced a scalar-fallback failure when an optional 7,168-byte packed allocation took space needed by the PM worklist. The revised code reserves required queue, dirty-set, and local predecessor storage before attempting packing. A 42,000-byte uncached probe and 13,000- and 13,652-byte cached probes then fell back to scalar and completed with the baseline's 448 lifts and 4,224 attempts. The same review measured 216 → 756 cycles per vertex per pass for the initial radix sort on a three-vertex sparse fixture. Stable insertion sort through eight vertices brought the fixture to 156 cycles in the review harness. The writer's rerun counted 523 instructions per vertex per pass versus 740 at base and 3,201 before the fix. At nine vertices the radix fixture still used 1,199 instructions versus 487 at base. [SIMD review](../strahler-tree-experiments/.cache/codex/simd-results/REVIEW-lemire.md) · [Memory review fixes](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-biere.md#review-fixes)

The memory reviewer found that requesting PM SIMD in a differential test could exercise scalar at every round. The revised test requires an actual SIMD backend diagnostic on `pm_jump_order.pg` and `shave_strahler_three.pg` on x86-64 and arm64. Both triggered SIMD under QEMU with SSE2, and forcing scalar made the assertion fail. `strahler_two.pg` covers the `k=1` fallback. [Memory review](../strahler-tree-experiments/.cache/codex/simd-results/REVIEW-biere.md#finding) · [SIMD review fixes](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-lemire.md#review-fixes)

### Dropped

| Idea | Measurement and reason |
| --- | --- |
| Inline `pg_set_next` | AD on `rladdergame_300` moved from 84.89 to 82.92 billion cycles and from 20.43 to 20.30 s before word scans. On CABP with word scans, medians moved from 33.56 to 32.59 billion cycles and from 9.32 to 8.75 s, but the cycle pairs disagreed on direction. The inline-only build added 6.05 KiB of AD text. Word scans removed the two hot per-vertex calls. The SIMD reviewer rejected the inline. |
| Fuse the AD tree position test with skip lookup | CABP AD rose from 32.59 to 33.32 billion cycles and from 8.75 to 9.15 s. Retired instructions were 40.23 → 40.21 billion. The SIMD reviewer rejected the change. |
| Keep padded AD reachability lanes initialized across snapshots | On top of the tree candidate, omitting the validity clear on CABP AD gave 33.32 → 31.14 billion cycles and 9.15 → 8.65 s. The faster trials gave 29.05 → 29.03 billion cycles, and both variants retired 40.21 billion instructions. The apparent gain depended on the slower trial. The SIMD reviewer rejected the change. |
| Compile the packed PM comparison with AVX2/VEX | `rladdergame_300` retired 135.83 → 124.10 billion instructions, while cycles increased from 34.42 to 36.21 billion across two runs. CABP retired 46.93 → 45.39 billion instructions and its cycle difference varied with host load. |
| Use AVX-512VL gathers for AD | Against the tighter AVX2 loop, AD cycles were 69.34 → 69.21 billion on `rladdergame_300` and 35.90 → 36.10 billion on CABP. CABP AD-sym favored AVX-512VL in two trials (71.47 → 53.36 and 60.42 → 57.41 billion cycles) under varying host load. The variant retired more instructions on every measured workload. One x86 AD block implementation was kept. |
| Use the AD early exit alone | On `rladdergame_300`, early exit with the old min/max and blend used 71.09 billion cycles and 172.18 billion instructions. The kept combined change used 69.34 and 166.65 billion. The early-exit-only CABP AD-sym trial used 55.13 billion cycles and 99.12 billion instructions. |

[Memory report](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-biere.md#dropped-candidates) · [SIMD review verdict](../strahler-tree-experiments/.cache/codex/simd-results/REVIEW-lemire.md#verdict) · [SIMD report](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-lemire.md#candidates-dropped)

## 5. A/B regression gate

Times are summed solver seconds for games solved by both builds. The total ratio is candidate sum divided by base sum. The median takes the candidate/base ratio per common solve and weights each game equally. The last column counts common solves slower by both more than 10% and more than 0.5 s.

### Keiren, 200 games

| Backend | Common solves | Lost | Gained | Winner count or start winner mismatches | Endpoint changes | Common time, base → candidate | Total ratio | Median ratio | Slow outliers |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PM | 192 | 0 | 0 | 0 | 0 | 134.2 → 93.2 s | 0.694 | 0.984 | 0 |
| AD | 172 | 0 | 0 | 0 | 0 | 137.8 → 112.1 s | 0.813 | 0.979 | 0 |
| AD-sym | 171 | 0 | 0 | 0 | 0 | 121.7 → 99.0 s | 0.813 | 0.997 | 0 |

[Keiren gate summary](../strahler-tree-experiments/.cache/codex/simd-results/ab-simd-keiren.txt)

### SYNTCOMP 2026, 150 games

| Backend | Common solves | Lost | Gained | Winner count or start winner mismatches | Endpoint changes | Common time, base → candidate | Total ratio | Median ratio | Slow outliers |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PM | 139 | 1 (conversion) | 2 | 0 | 0 | 408.2 → 218.0 s | 0.534 | 0.996 | 0 |
| AD | 116 | 0 | 1 | 0 | 0 | 135.3 → 88.6 s | 0.655 | 0.998 | 0 |
| AD-sym | 115 | 0 | 0 | 0 | 0 | 111.9 → 91.4 s | 0.817 | 0.999 | 0 |

The base timed out on the two PM gains, `rladdergame_650.ehoa` and `rladdergame_670.ehoa`, and on the AD gain, `jgame_65_150.ehoa`. [SYNTCOMP gate summary](../strahler-tree-experiments/.cache/codex/simd-results/ab-simd-syntcomp.txt)

The recorded PM loss, `parity/jgame_90_500.ehoa`, failed in `knor --print-game` before the candidate solver ran. The same converter binary hit the 2 GiB address-space cap in two of six single-job reruns, both on candidate-labelled attempts. All four successful conversions produced byte-identical games by digest. PM solved all three base attempts in 40.6–41.3 s and the one converted candidate attempt in 14.8 s, with the same winner counts, odd start winner, and endpoint `(2,1)`. The raw loss remains in the table. The reruns place it at the converter memory boundary and leave zero solver-attributable losses. Base attempts [1](../strahler-tree-experiments/.cache/codex/simd-results/rerun-jgame_90_500-base-1.jsonl), [2](../strahler-tree-experiments/.cache/codex/simd-results/rerun-jgame_90_500-base-2.jsonl), and [3](../strahler-tree-experiments/.cache/codex/simd-results/rerun-jgame_90_500-base-3.jsonl) · [Candidate solve](../strahler-tree-experiments/.cache/codex/simd-results/rerun-jgame_90_500-cand-1.jsonl) · [Candidate conversion failures](../strahler-tree-experiments/.cache/codex/simd-results/rerun-jgame_90_500-cand-2.jsonl), [third attempt](../strahler-tree-experiments/.cache/codex/simd-results/rerun-jgame_90_500-cand-3.jsonl)

The full gate wall times, including preparation and timeouts with two jobs, were 16m 19s → 15m 05s for Keiren and 44m 28s → 38m 02s for SYNTCOMP. [Gate timestamps](../strahler-tree-experiments/.cache/codex/simd-results/gate.log)

## 6. CABP and Nester-7 timings

The entries give seconds / peak RSS in KiB. Medians are taken independently for time and RSS. Every run exited successfully and all nine base/candidate stats pairs matched byte for byte. [Timing log](../strahler-tree-experiments/.cache/codex/simd-results/gate-timing.log)

| Workload | Build | Run 1 | Run 2 | Run 3 | Median |
| --- | --- | ---: | ---: | ---: | ---: |
| CABP PM, default ratio search | Base | 11.15 / 281,536 | 11.31 / 281,676 | 11.16 / 281,728 | 11.16 / 281,676 |
| | Candidate | 9.06 / 263,620 | 9.10 / 263,860 | 8.93 / 263,800 | 9.06 / 263,800 |
| CABP AD, skip-chain-tab + iter | Base | 7.04 / 172,308 | 6.95 / 172,220 | 7.06 / 172,272 | 7.04 / 172,272 |
| | Candidate | 4.74 / 172,236 | 4.69 / 172,156 | 4.66 / 172,100 | 4.69 / 172,156 |
| Compact Nester-7 PM, skip-chain-tab + iter | Base | 437.32 / 142,448 | 436.78 / 142,328 | 434.89 / 142,540 | 436.78 / 142,448 |
| | Candidate | 335.94 / 139,232 | 338.42 / 139,300 | 339.28 / 139,348 | 338.42 / 139,300 |

The base/candidate median time ratios were 1.23× for CABP PM, 1.50× for CABP AD, and 1.29× for Nester-7 PM. Median peak RSS fell by 17,876 KiB (6.3%) for CABP PM, 116 KiB (0.07%) for CABP AD, and 3,148 KiB (2.2%) for Nester-7 PM.

## 7. Portability and tests

The portable x86-64 build uses the baseline ISA. PM uses SSE2 on x86-64 and NEON on arm64 for eligible packed passes. `STRAHLER_PM_BACKEND=scalar` forces the scalar path, and a SIMD request can fall back if the representation or allocation fails. AD uses an AVX2-targeted function behind runtime CPU dispatch on x86-64, a NEON implementation on arm64, and a portable block implementation where needed. `STRAHLER_AD_BACKEND=scalar` selects scalar reachability. AD's word scan uses portable integer operations on both architectures. The new PM mask and one-string logic covers both SSE2 and NEON, with the low-byte sum using SSE2 `psadbw` or NEON byte counts and a horizontal sum. The AD block reduction change is specific to AVX2.

- **Debug and heat maps.** The memory writer's final Meson run had 420 passes, 48 expected failures, one optional Oink oracle skip, and zero unexpected failures with `MALLOC_PERTURB_=0`. The SIMD writer reported the same full-suite totals before review fixes and 418 passes after the fix with two Git-writing version tests excluded. The three Git-free version cases passed separately. Both writers reproduced a system Graphviz 14.1.4 crash on a checked-in DOT golden with allocator perturbation enabled. Each writer passed all 50 heat-map tests using native release binaries, and the HEAD rerun passed all 51. [Memory report](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-biere.md#builds-and-tests) · [SIMD report](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-lemire.md#tests)
- **Differentials and fixtures.** With 32 seeded games plus fixtures, the memory and SIMD writers reported 2,336 and 1,635 passing comparisons, respectively. These covered stats, JSON, and recursive AD-sym. C tests checked stable PM order and the packed one-string successor against scalar, and compared AD AVX2 with the portable block across every pending mask and degrees one through four. The memory writer also reported 140 exact edge-fixture comparisons. [Memory report](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-biere.md#rerun) · [SIMD report](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-lemire.md#tests)
- **Patch replay.** The writers built and tested every prefix from an archive of `0a3509c`. Each memory prefix had 72 targeted passes and one expected failure. The first five SIMD prefixes passed 33 targeted tests each, and the final AD prefix passed 38. Each complete replay reproduced all 991 tracked paths of its writer's worktree. [Memory report](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-biere.md#rerun) · [SIMD report](../strahler-tree-experiments/.cache/codex/simd-results/REPORT-lemire.md#review-fixes)
- **Dynamic and ISA checks.** Targeted Valgrind and Clang ASan/UBSan tests passed. The sanitizer runs disabled LeakSanitizer because it could not attach in the sandbox. Valgrind supplied targeted leak checks. The SIMD writer replayed all 26 saved solver fuzz inputs and exercised PM SSE2 and portable AD in QEMU without AVX2 or POPCNT. The reviewers also ran short fuzz sessions and compiled the PM and AD NEON objects for `arm64-apple-macos11`. [Memory review verification](../strahler-tree-experiments/.cache/codex/simd-results/REVIEW-biere.md#verification) · [SIMD review verification](../strahler-tree-experiments/.cache/codex/simd-results/REVIEW-lemire.md#verification)

CI still needs to confirm macOS arm64 runtime parity, including actual NEON dispatch and the scalar differential, and run the project's clang-tidy 18 checks. Local clang-tidy 22 checks found no new diagnostics relative to base in the reviewed changes. [CI workflow](.github/workflows/tests.yml)

## 8. Machine and builds

The measurements used an Intel Core i7-11850H (16 logical threads), 15.3 GiB RAM, Fedora 44 x86-64, and GCC 16.2.1. The gate and standalone timing binaries were release builds from `scripts/build_family_tools.py` at the two named revisions, with assertions disabled and Lenstree and Python disabled. The SHA-256 values below are from the gate build provenance and agree with the executable bytes. [Build script](scripts/build_family_tools.py)

| Build | Source commit | Binary | SHA-256 |
| --- | --- | --- | --- |
| Base | `0a3509c166d7e046805fe94700267e78d8287330` | [pg2adot](.cache/simd/build-base/pg2adot.provenance.json) | `167586681c1bee9535d4d76552426e9b242a9374617042abddb0399980d6b900` |
| Base | `0a3509c166d7e046805fe94700267e78d8287330` | [pg2pmdot](.cache/simd/build-base/pg2pmdot.provenance.json) | `21b793431b26aaefa6bf090508a912888bb560643e3542af59170968a50f555f` |
| Candidate | `bf657fc652de9fb739733f32bbbbdf330c61d924` | [pg2adot](.cache/simd/build-cand/pg2adot.provenance.json) | `679d191a9ba8c5d8237310473cdeeee6fc9fa8bfe420b90fb87638c7d9cb7a70` |
| Candidate | `bf657fc652de9fb739733f32bbbbdf330c61d924` | [pg2pmdot](.cache/simd/build-cand/pg2pmdot.provenance.json) | `4a6585e0b3967f273591ca6503f1037952c9bbd708f518c2e7e40c6ca339c36b` |

The after profile used HEAD with debug symbols. The profiler build command was

```sh
meson setup build-prof-after --buildtype=release -Ddebug=true -Db_ndebug=true -Dlenstree=disabled -Dpython=disabled
ninja -C build-prof-after -j2
```

With `input` set to the corresponding file under the cached `inputs/` directory, the profile commands were

```sh
export STRAHLER_PM_BACKEND=simd LC_ALL=C
unset STRAHLER_AD_BACKEND
perf record -e cycles:u -o pm.data -- timeout 120 build-prof-after/pg2pmdot --algorithm=strahler --iter-shave --search=skip-chain-tab --format=stats "$input"
perf record -e cycles:u -o ad.data -- timeout 120 build-prof-after/pg2adot --algorithm=lifting --iter-shave --search=skip-chain-tab --format=stats --max-host-leaves=18446744073709551615 "$input"
perf record -e cycles:u -o sym.data -- timeout 120 build-prof-after/pg2adot --algorithm=lifting-sym --iter-shave --search=skip-chain-tab --format=stats --max-host-leaves=18446744073709551615 "$input"
```

The commands used `rladdergame_300.pg` and `cabp_swp.ehoa.pg` for all three algorithms, and `jgame_50_100.pg` for AD. The after table uses self overhead from `perf report --stdio --no-children --sort=symbol` for each recording.
