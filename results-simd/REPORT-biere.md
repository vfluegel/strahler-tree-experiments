# Memory work

## Kept changes

The changes below apply in order. The four patches were replayed on copies of the original files and reproduced the worktree sources byte for byte.

| Change | Files | Isolated measurement |
| --- | --- | --- |
| Inline bit membership, insertion and removal. The same definitions emit the original external symbols from `pg_set.c`. | `src/pg_set.h`, `src/pg_set.c` | PM on CABP went from 23.99 to 23.12 billion user cycles, 48.39 to 45.53 billion instructions, and 6.28 to 6.06 s. |
| Build PM order with a stable counting sort. Sparse priorities use stable byte-wise radix passes. Both use the vertex queue as scratch. Delay building predecessor spans for passes that return with all measures at TOP. | `src/pm_lift.c` | PM on CABP went from 23.12 to 18.56 billion cycles, 45.53 to 30.77 billion instructions, and 6.06 to 4.59 s. The removed sort records used 16 bytes per vertex, or 13.36 MiB on CABP. |
| Share the immutable PM vertex order and ordered predecessor spans across all passes of a command. Each result owns its vertex order. Direct lift calls and allocation fallback use the same order-building code. | `src/pm_lift.c`, `src/pm_lift.h`, `src/pg_game.h`, `src/pg2pmdot_command.c`, `tests/test_pm_lift.c` | PM on CABP went from 16.91 to 15.79 billion cycles, 29.24 to 28.56 billion instructions, and 4.79 to 4.47 s. These two variants both included the experimental `pg_set_next` inline. The shared array occupies 17.89 MiB on CABP. |
| Form the AD invalid set a word at a time from the reachability bytes, then consume the set bits in ascending vertex order. The partial word reads only active vertices. The same integer operations serve x86-64 and arm64. | `src/ad_lift.c`, `tests/test_lift_backends.py` | AD on rladdergame_300 went from 82.92 to 67.30 billion cycles, 163.12 to 135.54 billion instructions, and 20.30 to 16.99 s. Both variants in this comparison included the experimental `pg_set_next` inline. |

Each isolated figure is the median of two runs with the immediately comparable variant. The cache and word-scan measurements used the candidate combinations noted in the table.

The patch files are 01-inline-set.patch, 02-pm-stable-order.patch, 03-pm-reuse-order.patch, and 04-ad-word-scans.patch.

## Dropped candidates

- **Inline `pg_set_next`.** AD on rladdergame_300 went from 84.89 to 82.92 billion cycles and 20.43 to 20.30 s before the word scans. On CABP with word scans, it went from 33.56 to 32.59 billion cycles and 9.32 to 8.75 s. The CABP cycle pairs disagreed on direction. Instructions fell from 42.50 to 40.23 billion on CABP, and the AD executable gained 6.05 KiB of text in the inline-only experiment. The word scans removed calls at the two per-vertex sites in the lifting loop.
- **Combine the AD tree position test and the skip lookup.** AD on CABP went from 32.59 to 33.32 billion cycles and 8.75 to 9.15 s. It retired 40.21 billion instructions versus 40.23 billion with just word scans.
- **Initialize padded reachability lanes once and omit the validity-byte clear in packed snapshots.** With the AD tree candidate as the reference, CABP went from 33.32 to 31.14 billion cycles and 9.15 to 8.65 s. The better trial for each variant was effectively tied at 29.05 versus 29.03 billion cycles. Both retired 40.21 billion instructions. I dropped the candidate because its observed cycle gain depended on the slower trial.

The AD word scans reuse the existing reachability workspace and invalid bitset.

## Output identity

Compared stdout, stderr and exit status against the supplied base for each run, with a 120-second timeout. The commands used `--iter-shave --search=skip-chain-tab` and the requested algorithms and formats. AD and AD-sym used `--max-host-leaves=18446744073709551615`. Both backend variables were set to the mode shown.

| Backend | Input | PM stats | AD stats | AD-sym stats |
| --- | --- | --- | --- | --- |
| simd | `cabp_swp.ehoa.pg` | Exact | Exact | Exact |
| simd | `jgame_50_100.pg` | Exact | Exact | Both time out |
| simd | `rladdergame_100.pg` | Exact | Exact | Exact |
| simd | `rladdergame_300.pg` | Exact | Exact | Exact |
| scalar | `cabp_swp.ehoa.pg` | Exact | Exact | Exact |
| scalar | `jgame_50_100.pg` | Exact | Exact | Both time out |
| scalar | `rladdergame_100.pg` | Exact | Exact | Exact |
| scalar | `rladdergame_300.pg` | Exact | Exact | Exact |

For `rladdergame_100.pg`, both PM JSON comparisons and both AD JSON comparisons had identical stderr. The JSON stdout differed only in the Git version field, where the normal worktree build adds `-dirty`. I rebuilt the version-dependent objects with the exact base stamp and linked them against the same release solver libraries. All four JSON comparisons then matched byte for byte. The same check on `strahler_two.pg` matched PM, AD and AD-sym DOT and stats, and matched both AD trace streams byte for byte with the shared stamp.

With default AD dispatch, seven of eight AD and AD-sym stats comparisons matched byte for byte. Both AD-sym runs on `jgame_50_100.pg` timed out.

## Release benchmark

Three runs per binary and workload, with one timed run at a time pinned to CPU 6 of an Intel Core i7-11850H. The pair order was reversed on the second trial. PM requested SIMD and AD used automatic dispatch. `perf stat -e cycles:u,instructions:u` supplied cycles, instructions and wall time, and GNU time supplied whole-process peak RSS and page faults. Wall time varied with host contention. Median user CPU time is included to show that effect.

| Workload | User cycles, billions | Instructions, billions | Wall, s | User CPU, s | Peak RSS, MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| rladdergame_300 PM | 36.65 → 34.30 (-6.4%) | 142.27 → 135.17 (-5.0%) | 10.14 → 9.62 | 10.07 → 9.59 | 3.0 → 3.0 |
| rladdergame_300 AD | 85.27 → 68.59 (-19.6%) | 175.08 → 136.19 (-22.2%) | 49.07 → 40.15 | 24.82 → 19.96 | 68.2 → 68.0 |
| CABP PM | 22.84 → 17.50 (-23.4%) | 48.39 → 30.13 (-37.7%) | 15.46 → 11.33 | 6.64 → 5.14 | 249.5 → 225.5 |
| CABP AD | 35.30 → 35.75 (+1.3%) | 52.61 → 42.51 (-19.2%) | 19.94 → 20.00 | 10.30 → 10.21 | 168.2 → 168.2 |
| CABP AD-sym | 75.52 → 65.99 (-12.6%) | 104.17 → 84.27 (-19.1%) | 39.05 → 36.26 | 19.73 → 18.56 | 203.1 → 203.2 |

Whole-process minor faults, as median base → final counts.

- rladdergame_300 PM 572 → 559
- rladdergame_300 AD 17,184 → 17,180
- CABP PM 723,070 → 445,927
- CABP AD 228,759 → 228,757
- CABP AD-sym 438,129 → 438,130

Every measured run recorded zero major faults.

Individual runs below are in trial order. Each entry is user cycles in billions, instructions in billions, and elapsed seconds.

| Workload | Binary | Run 1 | Run 2 | Run 3 |
| --- | --- | ---: | ---: | ---: |
| rladdergame_300 PM | Base | 36.46 / 142.27 / 9.90 | 36.65 / 142.27 / 10.14 | 36.70 / 142.27 / 10.58 |
| rladdergame_300 PM | Worktree | 34.30 / 135.17 / 9.62 | 34.32 / 135.17 / 9.61 | 34.25 / 135.17 / 10.24 |
| rladdergame_300 AD | Base | 85.05 / 175.08 / 24.90 | 85.27 / 175.08 / 49.07 | 85.43 / 175.08 / 54.06 |
| rladdergame_300 AD | Worktree | 68.64 / 136.19 / 32.45 | 68.59 / 136.19 / 40.15 | 68.45 / 136.19 / 42.38 |
| CABP PM | Base | 26.80 / 48.39 / 18.13 | 22.83 / 48.39 / 15.46 | 22.84 / 48.39 / 15.31 |
| CABP PM | Worktree | 17.59 / 30.13 / 11.34 | 17.50 / 30.13 / 11.33 | 16.08 / 30.13 / 10.24 |
| CABP AD | Base | 32.72 / 52.61 / 19.59 | 35.30 / 52.61 / 19.94 | 37.55 / 52.61 / 21.67 |
| CABP AD | Worktree | 35.76 / 42.51 / 20.00 | 35.75 / 42.51 / 20.89 | 30.79 / 42.51 / 18.26 |
| CABP AD-sym | Base | 77.74 / 104.17 / 44.80 | 75.52 / 104.17 / 37.52 | 70.63 / 104.17 / 39.05 |
| CABP AD-sym | Worktree | 67.65 / 84.27 / 36.26 | 65.99 / 84.27 / 36.89 | 58.11 / 84.27 / 34.94 |

## Builds and tests

- Built `build-rel` with `--buildtype=release -Db_ndebug=true -Dlenstree=disabled -Dpython=disabled` and `build-dbg` with default debug options using Ninja at `-j2`. Release uses the default x86-64 target with LTO disabled. The release archive still defines all four set-operation symbols.
- The full debug suite ran with `--num-processes 2`. The default run recorded 419 passes, 48 expected failures, one skip for the unavailable Oink oracle, and one Graphviz crash. Graphviz 14.1.4 also segfaulted when run directly on the checked-in `tests/golden/pm_strahler_incremental.out` with `MALLOC_PERTURB_=1`. The full rerun with `MALLOC_PERTURB_=0` recorded 420 passes, 48 expected failures, one skip and zero failures.
- `tests/test_kt_heatmap.py` recorded 35 passes and 15 skips with the default build lookup. Setting `STRAHLER_BUILD_DIR=build-rel` exercised the native binaries and all 50 passed.
- The seeded differential suite ran with 32 generated games, the supplied base binaries as the scalar reference, and all configured backends. All 2,336 comparisons passed, including JSON documents, stats, and the recursive AD-sym checks. The C PM tests also check sparse priorities spanning several radix buckets, equal priorities, and cached predecessor order.
- A Clang 22 `-Werror` ASan/UBSan build passed six targeted tests, including the solver fuzz corpus replay and backend differential suite. LeakSanitizer could not run under the sandbox, so the passing run used `ASAN_OPTIONS=detect_leaks=0`.
- Targeted Valgrind checks passed for `test_pg_set`, PM on `strahler_two.pg`, and AD on `rladdergame_100.pg`.
- Clang-tidy 22 reported the same `errno` diagnostic on the original and updated `pg2pmdot_command.c`. Clang-tidy 18 and macOS arm64 were unavailable in this worktree.

## Review fixes

- Reserve the PM queue and dirty set, plus local predecessor storage on the
  uncached path, before optional SIMD packing. All-TOP passes skip sweep
  storage. The fully seeded path reports its backend before returning.
- Use stable insertion sort for sparse games with up to eight vertices. Dense
  priorities use counting sort. The first radix scatter fills the destination,
  so only the input array is seeded.
- The 42,000-byte uncached probe and the 13,000- and 13,652-byte cached
  probes denied the 7,168-byte packed allocation. Each completed through
  scalar with the baseline's 448 lifts and 4,224 attempts. Direct order
  checks covered 7, 8 and 9 vertices, equal keys and dense and sparse keys
  spanning one to four bytes.
- In the three-vertex sparse harness, the fix reduced retired instructions
  from 3,201 to 523 per vertex per pass. The base retired 740. The nine-vertex
  radix fixture still retired 1,199 per vertex per pass versus 487 in the base.

### Rerun

- The full debug suite with `MALLOC_PERTURB_=0` had 420 passes, 48 expected
  failures, one skipped Oink oracle and zero failures.
- The 32-game differential against the supplied base passed all 2,336
  comparisons. All 50 heatmap tests passed against the release build.
- The four-input stats rerun matched stdout, stderr and exit status in all
  22 completed comparisons, with 11 each in SIMD and scalar. AD-sym on
  `jgame_50_100.pg` hit the 120-second limit in both binaries under each
  backend. All four timed-out runs produced empty stdout and stderr.
- Six targeted Clang ASan/UBSan tests passed with leak detection disabled,
  including the solver fuzz corpus replay and both PM backends.
- With matching version stamps, 18 stats, JSON, DOT and trace comparisons
  were byte-identical. Another 140 edge-fixture comparisons matched.
- Each patch passed `git apply --check` and was replayed with `patch` in a
  Git archive of `0a3509c` under `/tmp`. Each prefix built in debug and release
  and recorded 72 targeted passes and one expected failure. The full replay
  matched all 991 tracked files byte for byte, including symlink targets and
  executable bits. [Final series and per-patch measurements](patches-out/SERIES.md)
