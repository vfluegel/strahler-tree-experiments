# Nester games (CC0)

Original `.gm.bz2` files for plain n=1…7 and `_compact` n=1…4, from the `mlsolver`
archive of Jeroen Keiren (2018), *Parity games*, figshare,
[DOI 10.6084/m9.figshare.6004130.v1](https://doi.org/10.6084/m9.figshare.6004130.v1).
The dataset is dedicated to the public domain under **CC0**.
See [Benchmarks for Parity Games, FSEN 2015](https://arxiv.org/abs/1407.3121)
and the [generator](https://github.com/jkeiren/paritygame-generator).
The compact n=7 and n=8 fixtures were generated separately from the same formula.

**Provenance check.** Keiren passed the expanded `NesterSpec.form(n)` to
`mlsolver -ve --validity lmmc -pg`, adding `--option comp` for compact games.
MLSolver's stdout became the `.gm` file directly. All seven plain games and
all four archived compact games matched byte for byte, including the `bzip2 -9`
files. Local Zielonka runs gave identical winning regions on both copies
through n=5. In both formulas, the manifest's n is the number of binders
in each copy of F in `F | ~F`, indexed from 1 through n. Keiren's
`NesterSpec` transcribes MLSolver 1.2's `#nester(n)` macro and swaps the
fixpoints, using `nu` at odd indices and `mu` at even indices.
MLSolver's μ-first family has a different vertex count in all eleven cases.
At n=1 the plain games have 22 vertices and 26 edges for Keiren, 13 and 15 for the macro.
[Keiren's generator](https://github.com/jkeiren/paritygame-generator/blob/c3579ea8c2e04f569efeaf96a07108b166fe2ffe/cases/mlsolver/__init__.py#L23-L48) ·
[NesterSpec, commit 1557151b](https://github.com/jkeiren/paritygame-generator/blob/1557151b9c9a9ae7d8ed19f7bbbd552487b6b231/cases/mlsolver/formulas/__init__.py#L27-L49) ·
[MLSolver definitions](https://github.com/tcsprojects/mlsolver/blob/ab507e346ff94a4eb7ba5c3c13f85a0651bdfecd/test/defs.txt#L13-L26) ·
[MLSolver's family in notebook 08b](../08b-nester-mu.ipynb).

<details>
<summary>Build fingerprints and reproduction</summary>

Keiren's installer identifies MLSolver by tarball URL. The January 2013 archive
identifies itself as MLSolver 1.2 and predates the first public source import
(`ab507e3`, June 2013). Its `test/defs.txt` is byte-identical to that import's.
The installer also fetches PGSolver 3.2 and copies its configuration into
MLSolver. That leaves `PGSOLVER` unset, so the print-game build links only
the bundled TCSlib.
[Installer](https://github.com/jkeiren/paritygame-generator/blob/c3579ea8c2e04f569efeaf96a07108b166fe2ffe/install_prerequisites.sh#L94-L182).

| Input or executable | SHA-256 |
| --- | --- |
| [mlsolver.tgz](https://dl.dropboxusercontent.com/s/ivxdpn6hqxduwuj/mlsolver.tgz) | `d92cf78567a6b261f5135edd0791f2f8d60b23c2eeade83eb379164f08af2f8b` |
| [pgsolver.tgz](https://dl.dropboxusercontent.com/s/ce4xwo055t4ffqr/pgsolver.tgz) | `5f55823820c95196936bc2c62f062ce90a27e222ee2e2e7f3aa065d682a2b634` |
| [ocaml-4.00.1.tar.gz](https://caml.inria.fr/pub/distrib/ocaml-4.00/ocaml-4.00.1.tar.gz) | `b48d5c7d3bf4a0cd6125f8fdfc1f654dd65586087399dc9f14716d7b9535e87a` |
| Local MLSolver 1.2 | `0e20e640c49da302afa96c34e98bf9ca3d55469dd1851c78ba81073ba6ce84da` |
| Local pg2adot (`93068610`, release build) | `97e0701938ab278240c024915cdf78c4d608aad9eea11c2cf66cd26d1e963f7f` |

OCaml 4.00.1 was built locally on x86-64 with GCC 15.3.1. Its configure
`-cc` argument was `gcc -std=gnu11 -fcommon -no-pie -Wno-error=implicit-int -Wno-error=implicit-function-declaration -Wno-error=incompatible-pointer-types`.
For modern glibc, `asmrun/signals_asm.c` allocates the alternate signal stack
with `caml_stat_alloc(SIGSTKSZ)` at initialization. After `make -j1 world.opt`
and `make -j1 install`, the local compiler was placed on `PATH`. Following
Keiren's installer, MLSolver used PGSolver's configuration with `OCAML_DIR`
set to the local compiler's library, then `make -j1 all`.

To repeat both formula expansions and the winner checks, run this from the repository root.

```sh
systemd-run --user --scope -q -p MemoryMax=2G nice -n 19 env OCAMLRUNPARAM=o=40 \
  python3 scripts/check_nester_mlsolver.py \
  .cache/mlsolver/mlsolver/bin/mlsolver .cache/mlsolver/repo-build/pg2adot
```

</details>

`history.csv` is the Nester-only extract of the repository's `keiren/results.csv`,
with every original column and row preserved. Its solver_build column records
an older solver. Notebook 07 reads the full repository CSV (also bundled in
the notebooks zip), falling back to this extract with a message if it is absent.
The eleven archived fixtures retain their original compressed bytes.

Notebook 08 uses all seven plain games. `plain-manifest.json` records their
SHA-256 checksums, graph sizes, normalized priority bounds and theoretical
host caps. `lexicographic-results-simd-600s.json` contains the current comparison;
`lexicographic-simd-600s.json` records the fresh measurements and stopping
frontiers. All six methods are rerun from n=1 after the portable lifting changes,
with the same 600-second / 2-GiB limits and two workers. Earlier completed cases
retain their host choices, trees, winners and other non-timing metrics.

Notebook 08 compares AD at fixed (4,3) on plain Nester-6 and compact Nester-7.
MLSolver 1.2 generated both compact fixtures from Keiren’s formula with `--option comp`.
The original generation record covers Nester-7 and the one-hour Nester-8
timeout under 2 GiB. [Compact Nester-7](Nestern=7_compact.gm.bz2) ·
[Original generation record](compact-generation-provenance.json) ·
[Nester-6 symmetric runs](fixed-ad-4-3-n6-3600s.json) ·
[AD comparison and lexicographic follow-ups](fixed-compact-and-n6-ad.json)

Compact Nester-8 finished under a 12 GiB generation cap. The fixed-pair recording includes the local Zielonka reference, both AD-sym timeouts at (4,3), and the memory estimates that prevented (5,4) from starting under 2 GiB. A separate 6 GiB recording, [fixed-ad-sym-compact-n8-5-4-6gib-3600s.json](fixed-ad-sym-compact-n8-5-4-6gib-3600s.json), has both AD-sym methods solving at (5,4) in about 774 s, with the reference winners.
[Compact Nester-8](Nestern=8_compact.gm.bz2) · [Generation record](compact-8-generation-provenance.json) · [Fixed pairs and reference](fixed-ad-sym-compact-n8-3600s.json) · [Reference winners](references/76103416371ba21491295419b3296339f811bdc266dcd968724d91841322c0f0.winners.gz)

With a 2 GiB cap, PM+iter solved compact Nester-7 in skip-chain-tab order at (6,4) in 428.9 s. Compact Nester-8 reached the one-hour deadline.
[Nester-7 search recording](pm-iter-skip-chain-tab-compact-n7-3600s.json) · [Nester-8 search recording](pm-iter-skip-chain-tab-compact-n8-3600s.json)

On plain Nester-6 the one-hour symmetric runs at k=3 used 2 GiB for t=4…6 and 8 GiB for t=7…10.
[Original probes](fixed-ad-sym-k3-n6-3600s.json) · [Larger t](fixed-ad-sym-k3-n6-large-t.json)

The plain Nester-6 AD timeout in that comparison came from the local pilot record
`6-AD-fixed.json`. The reused row identifies the original record by its SHA-256
and names the decompressed fixture `Nestern=6.gm`.

The notebook reads the saved [Nester-1 host drawings](nester-1-host-views.json)
and [Nester-3 answer trees](nester-3-ad-sym-views.json).

To repeat the experiment with the checkout's library selected, use a new output
path so the committed measurements stay intact:

```sh
python jupyter-examples/lexicographic_nester.py rerun-timeouts --frontier --rerun-all --seconds 600 --jobs 2 --baseline jupyter-examples/nester/lexicographic-results-repeat-shaving-600s.json --output /tmp/nester-rerun-600s.json
```

`python jupyter-examples/lexicographic_nester.py collect` rebuilds the notebook's
consolidated table from the saved SIMD recording. [SIMD.md](../../SIMD.md)
describes the selected backends and matched-input benchmarks.

The preserved `lexicographic-results-repeat-shaving-600s.json` contains the
previous corrected comparison: every method was remeasured from n=1 with a 600-second / 2-GiB budget,
repeating `(k,t)` after a productive shaving round and advancing only when a
round removes no vertices. `lexicographic-repeat-shaving-600s.json` stores the
fresh measurements and each method's stopping frontier. Every displayed
measurement comes from the corrected build; older results serve only as a
winning-region reference and remain unchanged.

Run `python jupyter-examples/lexicographic_nester.py rerun-timeouts --frontier --rerun-all --seconds 600 --jobs 2`
from the repository root with the corrected checkout's library selected,
followed by `python jupyter-examples/lexicographic_nester.py collect`.

The preserved `lexicographic-results-600s.json` contains the earlier comparison,
including the earlier successes and ten-minute reruns. `lexicographic-timeouts-600s.json`
records those new measurements with the same 2-GiB memory limit. Each method
starts at its first previous timeout and proceeds in increasing n only after
a success. Its first unsuccessful run stops that method, leaving larger
instances unmeasured at 600 seconds. The file records each method's frontier.
Completed cases retain their original times and provenance.

Run `python jupyter-examples/lexicographic_nester.py rerun-timeouts --frontier --seconds 600 --jobs 2`
from the repository root with the checkout's library selected, followed by
`python jupyter-examples/lexicographic_nester.py collect`. Checkpoints resume
only when the binary, fixtures, baseline and limits match.

The preserved `lexicographic-results-300s.json` contains one result per game/method
for AD, symmetric AD and PM, with and without iterative shaving, under a
five-minute budget and a 2-GiB address-space limit on Linux. It includes the Nester-1 certificate
trees. Each row identifies its source recording; binary and fixture checksums
preserve the measurement provenance. Completed cases retain their measured
time; unresolved cases through Nester-5 were rerun with the full five-minute
allowance. After all four methods timed out there, the run stopped. Nester-6–7
are marked beyond the frontier, with no five-minute measurement reported.

`lexicographic-symmetric-300s.json` adds `AD-sym` and `AD-sym+iter` under the
same limits and stopping point, using `lifting-sym` with
`search='lexicographic'`. The original four methods' measurements are preserved.
From the repository root, with the checkout's library selected, run
`python jupyter-examples/lexicographic_nester.py run-symmetric --jobs 2` and
then `python jupyter-examples/lexicographic_nester.py collect` to reproduce
the extension. The first command resumes completed cases only when the binary,
fixtures and limits match.

The original recordings are `lexicographic-results.json` and
`lexicographic-timeouts-{60,300}s.json`. The first run used one worker;
the five-minute rerun used two, each with its own memory and time limit.
`python lexicographic_nester.py collect` publishes the newest completed comparison,
preserving measurement provenance and each method's stopping point.

Notebook 07 keeps its original n<=4 live experiment.
