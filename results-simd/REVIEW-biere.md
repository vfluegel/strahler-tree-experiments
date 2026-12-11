# Memory work review

Reviewed the worktree against `0a3509c` and checked the claims in `REPORT-lemire.md`. I found no solver correctness regression in the six changes. One fixture check should enforce SIMD coverage before it counts as a backend differential test.

## Finding

**P3. Require a SIMD pass in the new PM fixture check.** `simd` is a backend request. The test only compares results and can pass if the requested backend falls back on every round. On this x86-64 build, `strahler_two.pg` completed at `k=1` on scalar in every pass. `pm_jump_order.pg` entered SIMD at `k=2,t=1`, and `shave_strahler_three.pg` entered at `k=3` and `k=4`. On SSE2 and NEON CI, run those last two cases once with `STRAHLER_BACKEND_REPORT=1` and require at least one `PM strahler backend simd` line per case. Keep the existing comparison without diagnostics. `strahler_two.pg` can still cover the `k=1` fallback. [tests/test_lift_backends.py](tests/test_lift_backends.py#L62)

## Kernel review

- **PM scalar population counts.** Every live string mask is a nonempty run of low ones. The selected carry lane has a nonzero mask and at least one zero symbol, so both `clz` arguments are nonzero. The retained prefix has exactly `8 - reset` bits. For append, `mask + 1` is the next bit and the branch has budget for it. The eight-bit bound keeps all the shifts in range. The fresh GCC release object uses no POPCNT instruction or libgcc population-count call in the packed PM code. [src/strpm_simd.c](src/strpm_simd.c#L259)
- **PM comparison.** Packing starts with zeros, and truncation and successor preserve zero symbol bits outside each live mask. Where both masks have a bit, the comparison reduces to the original symbol comparison. Where only one mask has a bit, the mask XOR already marks the difference. The least significant difference probes the same lane in `wins` on both ISAs. SSE2 emits two mask bits per lane and NEON emits one. TOP and negative cutoffs still take their existing branches. A comparison tie still keeps the same successor. [src/strpm_simd.c](src/strpm_simd.c#L342)
- **PM low-byte count.** Shifting before counting drops one set bit from each nonempty mask and leaves empty lanes at zero. The truncation needs one total, so a horizontal sum suffices. Even a vector with eight full bytes sums to 64. `psadbw` is SSE2, and the arm64 object emits `cnt` and `addv`. The 16-byte loads and stores still use `memcpy` on three complete arrays. [src/strpm_simd.c](src/strpm_simd.c#L104)
- **PM deferred current load.** The count and first level give the same TOP test as the loaded label. The successor loop reads the measure arena and updates local copies. The only store follows the final comparison, so the deferred read sees the same contents even on a self-loop or a targeted self-lift. Attempts still increment before the TOP check and lifts still increment after the store. [src/strpm_simd.c](src/strpm_simd.c#L390)
- **PM one-string successor.** With `k=2`, initialization creates one string and subsequent labels have one string or are TOP. The common entry handles empty labels and negative cutoffs. With no preceding lanes, the generic stuck test reduces to `t==0` or a full mask with all ones or the last-level `0,1,…,1` string. The shortened carry keeps its prefix at the same level. A carry through the leading zero moves to the next level, with the last level excluded by the stuck test. The additional function duplicates these branches of the generic successor. The report's isolated ladder result and exhaustive string test justify the extra code. [src/strpm_simd.c](src/strpm_simd.c#L209)
- **AD AVX2 block.** Each even key is already settled, so an all-even block yields the same zero change mask. In a mixed block, the sign bit holds the old key's low bit until the limit test clears or retains it. The final XOR only clears that low bit on selected lanes. One successor needs no ownership selection. For multiple successors, `owned` is `0` or `-1` per lane. Complement reverses signed order, including at the integer endpoints. Gather and store addresses remain within the packed arrays. Layout rounds up to eight slots, repeats valid edges for padding, and requires positive degree. The signed offsets address keys within the same allocation. Padded keys are even and padded limits are initialized. `__m256i_u` matches the unaligned loads and store. There is still one final store after the gathers on the updating path. The caller sees the same lane mask, sweep count, and dirty notifications. [src/lift_simd_x86.c](src/lift_simd_x86.c#L55) · [src/ad_reach.c](src/ad_reach.c#L86)

## Scope and memory

The production diff is confined to `strpm_simd.c` and `lift_simd_x86.c`. Search, scheduling, and command handling are outside the diff. PM still owns one packed measure array per pass and frees it through the existing cleanup path. AD still owns the packed buffers through `ADReach` and initializes keys and limits for each snapshot. The new code has no allocation, escaping pointer, or persistent state. [src/pm_lift.c](src/pm_lift.c#L315) · [src/ad_reach.c](src/ad_reach.c#L531)

`STRPMVector` remains 56 bytes, aligned to 2, with three 16-byte arrays and the count at offset 48. `Label` remains 64 bytes, aligned to 16. Clang's layout dump and `-Wpadded` gave the same layouts and existing padding warnings before and after. The deferred load keeps the full current label out of the successor loop. An AD block starts with 32 bytes of keys. Each skipped block avoids 32 bytes of indices and up to eight key reads per edge row, plus the limit load and store. Degree one avoids the owner load and reduction. The allocated working sets stay the same size.

## Verification

- Fresh GCC release and debug builds used `ninja -j2`. Debug Meson with `--num-processes 2` and `MALLOC_PERTURB_=0` gave 420 passes, 48 expected failures, one optional Oink skip, and zero unexpected failures. Graphviz 14.1.4 independently crashed with `MALLOC_PERTURB_=10` on the checked-in golden. The requested venv passed all 50 heatmap tests.
- The release CLI differential run against the supplied baseline passed all 1,635 comparisons with 32 seeded games plus fixtures, including JSON, statistics, and recursive symmetric AD checks. The C tests covered 446,275 PM successors, 6,706 truncations, and 4,262,418 comparisons, plus AD snapshots against a reference implementation.
- The targeted QEMU x86-64 runs passed with SSE3, SSSE3, SSE4.1/4.2, POPCNT, AVX and AVX2 disabled. PM exercised SSE2 and AD reported portable fallback. The host AD test exercised AVX2. Clang 22 compiled the PM and AD NEON objects for `arm64-apple-macos11` with warnings as errors using freestanding C header stubs. macOS runtime tests and clang-tidy 18 were unavailable. Clang-tidy 22 with the repository config reported no diagnostics in the changed files.
- Memcheck found zero errors and zero leaks in both focused binaries. A fresh Clang ASan/UBSan build passed both binaries, all 26 saved solver replay inputs, and 20-second fuzz runs of each target. Solver fuzzing ran 259 cases and parser fuzzing ran 173,893. LeakSanitizer failed to attach in this sandbox, so the sanitizer runs used `detect_leaks=0`. Memcheck supplied the leak checks.
- A temporary sanitized harness matched the scalar one-string successor at depths 1, 2, 4 and 32,766, including empty labels, the last level, and the full bit budget. The same harness compared AVX2 with portable AD through degree 64 using mixed owners, signed integer endpoints, self-edges, and interior gather bases. The full tests also cover the packed `k=9,t=7` boundary, inactive vertices, partial blocks, and empty subgames. The CLI compacts priorities before lifting, and the direct PM entry checks the priority bound before converting to `int`. [src/pg_preprocess.c](src/pg_preprocess.c#L264) · [src/pm_lift.c](src/pm_lift.c#L198)

## Output identity

I used the supplied `base/` binaries and capped each solver run at 120 seconds. Exit codes and raw stdout and stderr matched for the sampled `--format=stats` runs on all four cached inputs. This includes all five workloads in the performance table, PM on `jgame_50_100.pg`, and PM, AD and AD-sym on `rladdergame_100.pg` with both the accelerated and scalar backends. On the `rladdergame_100.pg` JSON checks, the only byte difference was the version value from the dirty checkout.

All three solver commands produced identical DOT on `shave_strahler_three.pg`. AD and AD-sym trace events matched byte for byte after substituting the header's version value. Those fixture runs selected `dirty` explicitly to exercise packed AD on a small subgame. The comparison used the same trace path on both invocations because the header records command-line options.

The empty file and header-only file returned the same parse error. Both one-vertex self-loops and the sparse-priority games, including a game containing `UINT64_MAX`, matched in JSON and stats after the version substitution. Fixed PM at `(9,7)` on `rladdergame_100.pg` hit the cap on both binaries. I stopped the remaining fixed-parameter ladder runs after checking a depth-ten chain. On that chain, both binaries matched at `(2,0)`, `(2,7)`, `(9,7)`, `(10,7)`, and `(2,8)`. Backend diagnostics confirmed SIMD for the first three and scalar fallback for the last two.

## Performance spot checks

One run per binary and workload, pinned to logical CPU 2 on the same i7-11850H model as the report. The release commands used the target flags and compared stats on each pair. Perf counted user-space cycles and instructions. GNU `time` measured wall time, process peak RSS and page faults. Some spot checks overlapped validation on the SMT sibling, so load can affect the cycle and wall comparisons.

| Workload | Cycles, billions | Instructions, billions | Wall, seconds | Peak RSS, MiB |
| --- | ---: | ---: | ---: | ---: |
| `rladdergame_300` PM | 36.46 → 24.43 (−33.0%) | 142.27 → 103.15 | 13.75 → 7.87 | 48.2 → 48.1 |
| `rladdergame_300` AD | 85.01 → 79.05 (−7.0%) | 175.08 → 166.65 | 27.63 → 38.47 | 68.0 → 68.0 |
| `cabp_swp.ehoa` PM | 34.57 → 33.50 (−3.1%) | 48.39 → 47.07 | 10.91 → 10.60 | 249.4 → 249.5 |
| `cabp_swp.ehoa` AD | 40.58 → 32.97 (−18.8%) | 52.61 → 49.84 | 22.70 → 19.67 | 168.3 → 168.1 |
| `cabp_swp.ehoa` AD-sym | 90.72 → 72.74 (−19.8%) | 104.17 → 97.47 | 43.31 → 21.05 | 203.0 → 203.2 |

Retired instruction counts agree with the reported totals within 0.01 billion. The ladder PM cycle gain reproduces, and both cabp AD cycle counts fall materially. A ladder AD repeat pinned to logical CPU 1, on a separate physical core from the validation runs, gave 84.92 → 69.08 billion cycles (−18.7%) and 22.73 → 18.49 seconds. The first ladder AD result shows the size of the run variation. Cabp PM shows little cycle or wall movement. Peak RSS differed by at most 208 KiB across a pair, and minor faults differed by at most 11 with zero major faults. These measurements cover the full process. The isolated PM changes and individual AD alternatives use the report's measurements. Per-phase and cache-miss counters are unmeasured here. The supplied profile assigns 81.54% of ladder PM cycles to `strpm_simd_lift` and 47.50% of ladder AD cycles to `lift_block_avx2`.

## Verdict

| Change in report order | Verdict | Reason |
| --- | --- | --- |
| Remove scalar population-count calls from packed PM successors | accept | The contiguous-mask invariant permits the shorter carry and append operations and removes the baseline library calls. |
| Keep the first differing PM lane in a mask | accept with the fix described | The comparison is equivalent on valid labels. Require an actual SIMD pass in the two eligible fixture runs. |
| Count only the low byte of PM masks | accept | The count and horizontal sum are bounded by the packed representation and use baseline SSE2 or NEON. |
| Delay loading the current PM label | accept | A self-lift still reads the original label and the successor loop carries the address instead of the vectors. |
| Use a one-string PM successor for `k == 2` | accept | Scalar parity at the string and depth boundaries and the measured ladder gain justify the separate path. |
| Skip completed AD blocks and reduce active blocks with one maximum | accept | The same keys and change mask result, with fewer reads on completed and degree-one blocks. |
