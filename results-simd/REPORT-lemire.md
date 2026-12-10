# SIMD work on the PM and AD lift kernels

## Changes to commit in order

The PM rows follow the order of the candidate builds. The changes to comparison, vector counting, and loading have separate function-level hunks in the same source file. The AD change is independent. Exploratory counts below are billions of user-space cycles and instructions for the whole solver.

| Change | Files and functions | Measured effect |
| --- | --- | --- |
| Remove scalar population-count calls from packed PM successors | `src/strpm_simd.c`, carry and append cases in `successor` | On rladdergame_300, 142.26 → 139.71 billion instructions (−1.8%) and 36.53 → 36.38 billion cycles (within run variation). The carry uses the bit width of the contiguous low-bit mask and the known length of the retained prefix. Adding one to the mask gives the bit to append. These operations compile on SSE2-baseline x86-64 and arm64. |
| Keep the first differing PM lane in a mask | `src/strpm_simd.c`, `compare` and removal of `first`. `tests/test_lift_backends.py` adds three fixture games using the target search flags. | On rladdergame_300, 36.38 → 34.42 billion cycles (−5.4%) and 139.71 → 135.83 billion instructions (−2.8%). Clearing out-of-string bits is already part of packed label construction. The comparison identifies the first difference and checks the corresponding win bit without a variable-index vector extraction. |
| Count only the low byte of PM masks | `src/strpm_simd.c`, `popcount`, `sum`, `truncate`, and the prefix-count input in `successor` | On rladdergame_300, 34.37 → 33.28 billion cycles (−3.2%) and 135.83 → 133.49 billion instructions. SSE2 uses a byte-range count and `psadbw` for the truncation sum. NEON uses `cnt` and a horizontal sum. Shifting each mask once before the count excludes its leading symbol. |
| Delay loading the current PM label | `src/strpm_simd.c`, `strpm_simd_lift` | On rladdergame_300, the change alone retired 130.96 billion instructions versus 133.49 billion with immediate loads. Cycles were within run variation. With the one-string path enabled in both builds, delaying the load reduced cycles from 25.75 to 24.62 billion (−4.4%) and instructions from 106.52 to 103.15 billion. The successor loop now keeps only the address of the current label live after the TOP check. |
| Use a one-string PM successor for `k == 2` | `src/strpm_simd.c`, `successor_one` and its call in `successor`. `tests/test_strpm_simd.c` adds exhaustive one-string inputs. | On rladdergame_300, 33.24 → 24.49 billion cycles (−26.3%) and 130.96 → 103.15 billion instructions (−21.2%). Both architectures share this path. The differential test covers every string of each allowed length, every bit budget, and each cutoff at depth four. |
| Skip completed AD blocks and reduce active blocks with one maximum | `src/lift_simd_x86.c`, `lift_block_avx2`. `tests/test_ad_reach.c` adds a direct comparison with the portable block implementation. | On rladdergame_300, 84.85 → 69.34 billion cycles (−18.3%) and 175.08 → 166.65 billion instructions. The block exits before the first gather when all keys are even. Degree-one blocks bypass ownership reduction. In the raw input, 71.0% of ladder vertices and 70.4% of cabp vertices have one successor. For multiple edges, complementing the owner lanes reverses signed order, so one maximum produces both the owner's minimum and the opponent's maximum. The differential test covers every pending mask and degrees one through four, with negative and positive relative indices. |

The supplied profile put `strpm_simd_lift` at 81.54% of PM cycles on rladdergame_300 and `__popcountdi2` at 3.36%. In the baseline disassembly, libgcc calls in the carry and append paths also forced spills of live registers. `objdump -drwC -Mintel --disassemble=strpm_simd_lift` and the corresponding disassembly of `successor` confirm that the final PM kernels have no `__popcountdi2` call. The final AD assembly has a mask check before the first `vpgatherdd` and a single `vpmaxsd` reduction in its loop. Dispatch stays on the existing portable, SSE2, AVX2, and NEON paths.

## Candidates dropped

- **AVX2/VEX for the PM kernel.** Compiling the comparison candidate with `-mavx2` lowered instructions on rladdergame_300 from 135.83 to 124.10 billion. Cycles rose from 34.42 to 36.21 billion across two runs. On cabp, instructions fell from 46.93 to 45.39 billion and the cycle difference was smaller and sensitive to host load.
- **AVX-512VL gathers for AD.** On rladdergame_300, tighter AVX2 took 69.34 billion cycles and AVX-512VL took 69.21 billion. On cabp AD, they took 35.90 and 36.10 billion. Cabp AD-sym favored AVX-512VL in two trials (71.47 → 53.36 and 60.42 → 57.41 billion cycles), but the repeated trials had variable host load and the AVX-512VL variant retired more instructions on every measured workload. The AD change keeps one x86 vector implementation.
- **AD early exit alone.** The variant that kept the old min/max and blend ran at 71.09 billion cycles and 172.18 billion instructions on rladdergame_300, versus 69.34 and 166.65 billion for the kept loop. The early-exit-only trial on cabp AD-sym used 55.13 billion cycles and 99.12 billion instructions.

## Release benchmarks

Intel Core i7-11850H, x86-64, GCC 16.2.1, Linux. Each command ran three times per binary, alternating the supplied base and `build-rel` on logical CPU 2. `perf stat` counted user-space cycles and instructions. Wall time spans the full invocation and varies with host scheduling. Per-vertex counts divide the end-to-end medians by input size, including work from every round.

```bash
STRAHLER_PM_BACKEND=simd STRAHLER_AD_BACKEND=auto LC_ALL=C \
  taskset -c 2 perf stat -e cycles:u,instructions:u -- \
  "$binary" "${algorithm_flags[@]}" --iter-shave --search=skip-chain-tab \
  --format=stats "$input"
```

PM uses `pg2pmdot --algorithm=strahler`. AD and AD-sym use `pg2adot` with `--algorithm=lifting` or `--algorithm=lifting-sym` and `--max-host-leaves=18446744073709551615`.

| Workload | Median cycles (billions) | Median instructions (billions) | Median wall time (s) | Cycles / input vertex | Instructions / input vertex |
| --- | ---: | ---: | ---: | ---: | ---: |
| rladdergame_300 PM | 36.56 → 24.56 (-32.8%) | 142.26 → 103.15 (-27.5%) | 22.78 → 15.46 (-32.1%) | 7,863,426 → 5,283,064 | 30,601,186 → 22,186,574 |
| rladdergame_300 AD | 85.21 → 69.16 (-18.8%) | 175.08 → 166.65 (-4.8%) | 25.02 → 20.33 (-18.7%) | 18,329,411 → 14,876,493 | 37,659,721 → 35,845,722 |
| cabp_swp.ehoa PM | 25.28 → 24.93 (-1.4%) | 48.39 → 47.07 (-2.7%) | 8.36 → 8.27 (-1.0%) | 28,886 → 28,480 | 55,282 → 53,778 |
| cabp_swp.ehoa AD | 35.21 → 27.76 (-21.2%) | 52.61 → 49.84 (-5.3%) | 10.28 → 8.17 (-20.6%) | 40,228 → 31,718 | 60,102 → 56,939 |
| cabp_swp.ehoa AD-sym | 71.33 → 55.36 (-22.4%) | 104.17 → 97.47 (-6.4%) | 20.66 → 15.63 (-24.4%) | 81,489 → 63,246 | 119,016 → 111,359 |

### Individual runs

| Workload | Build | Cycles (billions) | Instructions (billions) | Wall time (s) |
| --- | --- | ---: | ---: | ---: |
| rladdergame_300 PM | base | 36.59, 36.56, 36.41 | 142.26, 142.26, 142.26 | 14.61, 22.78, 23.65 |
| rladdergame_300 PM | final | 24.56, 24.58, 24.52 | 103.15, 103.15, 103.15 | 14.56, 15.46, 15.68 |
| rladdergame_300 AD | base | 85.57, 85.00, 85.21 | 175.08, 175.08, 175.08 | 51.50, 25.02, 24.28 |
| rladdergame_300 AD | final | 69.16, 69.27, 69.11 | 166.65, 166.65, 166.65 | 24.78, 20.20, 20.33 |
| cabp_swp.ehoa PM | base | 27.64, 25.28, 25.05 | 48.39, 48.39, 48.39 | 9.02, 8.36, 8.30 |
| cabp_swp.ehoa PM | final | 26.04, 24.93, 24.31 | 47.07, 47.07, 47.07 | 8.59, 8.27, 8.08 |
| cabp_swp.ehoa AD | base | 36.05, 34.07, 35.21 | 52.61, 52.61, 52.61 | 10.86, 9.95, 10.28 |
| cabp_swp.ehoa AD | final | 27.76, 26.71, 27.98 | 49.84, 49.84, 49.84 | 8.17, 7.86, 8.25 |
| cabp_swp.ehoa AD-sym | base | 71.60, 71.26, 71.33 | 104.17, 104.17, 104.17 | 20.81, 20.66, 18.18 |
| cabp_swp.ehoa AD-sym | final | 55.36, 54.61, 55.53 | 97.47, 97.47, 97.47 | 16.25, 15.63, 14.36 |

## Output identity

Each process had `timeout 120`. The comparison checked the exit status and raw stdout and stderr separately. Each cell below covers both `STRAHLER_PM_BACKEND=simd` and `STRAHLER_PM_BACKEND=scalar`. AD and AD-sym used their automatic backend under both settings.

The release comparison build used the clean base Git description `v0.4.1-148-g0a3509c` in the generated Meson version header. A temporary build-time shim supplied that description to the version generator so JSON provenance would match byte for byte. An ordinary dirty-tree rebuild appends `-dirty`. The comparison used raw streams from binaries carrying identical generated version metadata.

| Input | PM stats | AD stats | AD-sym stats | PM JSON | AD JSON |
| --- | --- | --- | --- | --- | --- |
| cabp_swp.ehoa.pg | identical | identical | identical | — | — |
| jgame_50_100.pg | identical | identical | both timed out | — | — |
| rladdergame_100.pg | identical | identical | identical | identical | identical |
| rladdergame_300.pg | identical | identical | identical | — | — |

**26 byte-identical pairs, 2 paired timeouts, 0 mismatches.**

On the checked-in `shave_strahler_three.pg` fixture, DOT and stderr also matched for all three commands. The AD and AD-sym trace files matched byte for byte.

## Tests

- Built `build-rel` with `meson setup build-rel --buildtype=release -Db_ndebug=true -Dlenstree=disabled -Dpython=disabled` and `build-dbg` with `meson setup build-dbg`. Both used `ninja -j2`.
- The full debug suite finished with 420 passes, 48 expected failures, one optional Oink oracle skip, and zero unexpected failures with `MALLOC_PERTURB_=0`. The first run failed only in the system Graphviz 14.1.4 syntax check of the checked-in `tests/golden/pm_strahler_incremental.out`. `MALLOC_PERTURB_=10 /usr/bin/dot -Tdot -o /dev/null tests/golden/pm_strahler_incremental.out` reproduced the crash independently. The solver’s golden comparison passed.
- The requested venv’s `python -m pytest -q tests/test_kt_heatmap.py` passed all 50 tests with `STRAHLER_BUILD_DIR=build-rel`.
- The release CLI differential run with `tests/test_lift_backends.py build-rel --baseline <base> --cases 32` passed 1,635 comparisons, including checked-in test games, JSON, statistics, and recursive symmetric AD checks.
- The PM SIMD and AD reachability unit tests passed under Valgrind and under QEMU x86-64 with `Nehalem,-popcnt`. The latter exercised SSE2 PM and portable AD without AVX2 or POPCNT.
- Clang ASan/UBSan passed PM SIMD, AD reachability, and all 26 solver replay inputs. LeakSanitizer cannot attach in this sandbox, so the sanitizer rerun used `ASAN_OPTIONS=detect_leaks=0`. Valgrind provided the separate leak checks.
- Clang-tidy 22 reported no diagnostics in the changed C sources and tests. Clang compiled the PM and AD NEON sources for `arm64-apple-macos11`. macOS runtime tests and clang-tidy 18 were unavailable on this host.

## Review fixes

- The CLI differential test now runs `pm_jump_order.pg` and `shave_strahler_three.pg` once more with `STRAHLER_BACKEND_REPORT=1` on x86-64 and arm64. Each fixture must report `PM strahler backend simd`. The output comparisons still run with diagnostics disabled, and `strahler_two.pg` covers `k=1` fallback. Both eligible fixtures reported SIMD under QEMU with SSE2, and forcing the scalar backend made the new assertion fail.
- The debug Meson run used `MALLOC_PERTURB_=0` and two test processes. It recorded 418 passes, 48 expected failures, one optional Oink skip, and zero unexpected failures. The `test_version` and `source_version` Meson entries create temporary Git repositories and issue Git writes, so they were excluded. The three Git-free cases in `test_version.py` passed separately.
- The release differential run against the supplied base binaries passed all 1,635 comparisons with `--cases 32`. The requested venv passed all 50 heatmap tests.
- The four-input `--format=stats` rerun compared exit status and raw stdout and stderr for 24 base/final pairs. PM used `simd` and `scalar`. AD and AD-sym used `auto` for SIMD dispatch and `scalar` for the scalar runs. All 22 completed pairs matched byte for byte. Both AD-sym binaries reached the 120-second cap on `jgame_50_100.pg` in each backend mode.
- Each of the six patch prefixes applied in order with `git apply` to an archive of `0a3509c` and built with `ninja -j2`. All 33 targeted tests passed for each of prefixes 01–05. All 38 passed for prefix 06, which added the AD tests. After restoring `.git_archival.txt` from its exported form to its checkout bytes, all 991 tracked paths matched the worktree byte for byte, including symlink targets and executable bits. [Patch series](patches-out/SERIES.md)
