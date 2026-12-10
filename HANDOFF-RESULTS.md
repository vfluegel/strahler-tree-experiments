# Handoff results: data/extra-backends

Status as of 2026-12-10 06:50 CET. All three parts ran to completion; nothing was skipped. Caps that differ from the handoff: part B used `--memory-gib 8` as instructed, and part C generation used a 12 GiB cap and a 4 h limit.

## Machine

Intel Core i7-11850H (16 logical CPUs), 15.3 GiB RAM (16.08 GB), 7.6 GiB swap, Fedora Linux 44 (kernel 7.3.7), GCC 16.2.1, Python 3.14. Solvers were built from b02d900 with `scripts/build_family_tools.py local --revision HEAD` (empty patch). Every job ran in a `systemd-run --user --scope` with a memory cap.

## A. Missing heat-map backends (done)

New backends in `scripts/kt_heatmap.py` / `jupyter-examples/kt_maps.py`: `lifting-adaptive`, `pm-strahler-lexicographic`, `lifting-sym-lexicographic`, `lifting-sym-lexicographic+iter`, with the command lines from the plan.

Replay validation:

- `lifting-adaptive` keeps K = min(H, t+1) and records no history.
- PM lexicographic records its pass history from the native round counter. The counter must equal the endpoint's position in the k-major order (one pass per pair, t from 0 to t_max).
- AD-sym takes its endpoint from its own `Lexicographic search: complete at (K,t)` line, cross-checked against the player lines. Each player's K must be min(k, H) with k ≤ t_max + 1.
- AD-sym + iter prints only t per shaving round. The collector rebuilds K: a productive pass repeats its pair, and any other pass advances t or wraps to t = 0 at the next K. Replay checks the history against the lexicographic order.

Tests: `tests/test_kt_heatmap.py` (48 pass, including native round trips for each new backend).

Journals (60 s, 2 GiB per solver, 2 jobs, outer scope 6 GiB):

| Journal | Validator |
| --- | --- |
| `jupyter-examples/data/kt-heatmap/keiren-extra.jsonl` | coverage complete, 4,148 of 4,148 outcomes, 0 completions excluded by winner checks |
| `jupyter-examples/data/kt-heatmap/syntcomp-extra.jsonl` | coverage complete, 1,936 of 1,936 outcomes, 0 completions excluded by winner checks |

Validator output, Keiren:

```
Backend	Recorded	Solver runs	Solved	Partial	Timeout	Failed	Conversion	Memory	Crash	Other failures	Missing
AD adaptive	1037	902	849	0	40	148	0	27	0	121	0
PM lexicographic	1037	1017	933	0	55	49	0	43	0	6	0
AD-sym lexicographic	1037	902	853	0	35	149	0	28	0	121	0
AD-sym lexicographic + iter	1037	902	864	0	24	149	0	28	0	121	0
```

Validator output, SYNTCOMP 2026:

```
Backend	Recorded	Solver runs	Solved	Partial	Timeout	Failed	Conversion	Memory	Crash	Other failures	Missing
AD adaptive	484	412	351	0	61	72	14	0	0	58	0
PM lexicographic	484	470	370	0	100	14	14	0	0	0	0
AD-sym lexicographic	484	412	358	0	54	72	14	0	0	58	0
AD-sym lexicographic + iter	484	412	366	0	46	72	14	0	0	58	0
```

Notes:

- On Keiren, "other failures" are 115 priority-depth skips (left as is) and the same 6 invalid inputs as in `keiren.jsonl`. Every Keiren PG hash matches `keiren.jsonl`. Five `pgsolver/games/cliquegame(...)` members that `keiren.jsonl` records as member errors (a DNS failure) prepared normally here.
- SYNTCOMP: the pinned knor (`bddd57ab…`) was not on this machine. I rebuilt strahler-knors 9910afe; GCC 16 needed `-lgcc_eh` in place of `-lgcc_s_asneeded` for the static link. The result has digest `21ec4759…`. The collector's new `--knor-sha256` records both digests in the header. All 470 converted games have the same `pg_sha256` as `syntcomp.jsonl`, and the same 14 conversions fail.

## B. Nester-6 AD-sym at k = 3, t = 7…10 (done)

The machine has 16.08 GB, so it meets the ≥ 16 GB condition, if barely. The plan check kept every pair (host estimates 0.51, 1.18, 2.66 and 5.94 GB for t = 7, 8, 9, 10). Runs used `--memory-gib 8`, `--jobs 1`, 3600 s, unlike the published 2 GiB runs; the recording's `note` field says so. Output: `jupyter-examples/nester/fixed-ad-sym-k3-n6-large-t.json`.

| Backend | (3,7) | (3,8) | (3,9) | (3,10) |
| --- | --- | --- | --- | --- |
| AD-sym | timeout | timeout | timeout | timeout |
| AD-sym+iter | timeout | timeout | timeout | timeout |

All eight cases were still in the native solve at the deadline. As the plan says, timeouts rule nothing out: k = 3 remains open on Nester-6.

## C. Compact Nester-8 (done)

MLSolver 1.2 and OCaml 4.00.1 were built locally from the archived tarballs, whose digests match the provenance. The local binary's digest differs (`c48cabfd…`), but it regenerates compact Nester-7 byte for byte (`b7af9a81…`).

**Generation.** Same formula, `--option comp` and `OCAMLRUNPARAM=o=40` as Nester-7, under MemoryMax=12G, TasksMax=8 and a 4 h limit (the plan said to allow the machine's RAM; the published attempt used 2 GiB and 1 h). It finished in 1 h 25 min with a 9.9 GiB peak and no swap. Fixture `jupyter-examples/nester/Nestern=8_compact.gm.bz2`: 1,500,986 vertices, 3,458,739 edges, 21 priorities, normalized maximum 22, t_max 20, AD heights [12, 12]. Record: `jupyter-examples/nester/compact-8-generation-provenance.json`.

**Check.** Local Zielonka (`pg2adot --algorithm=zielonka --format=winners`, 2 GiB) solved it in 132 s, 475 MiB peak: Even wins 443,070 and Odd 1,057,916 vertices. The winner bitset is in `jupyter-examples/nester/references/7610341637….winners.gz`.

**Fixed pairs** (3600 s, 2 GiB, as for Nester-7), in `jupyter-examples/nester/fixed-ad-sym-compact-n8-3600s.json`:

| Backend | (4,3) | (5,4) |
| --- | --- | --- |
| AD-sym | timeout | memory preflight (estimated host 3.80 GB > 2 GiB), not run |
| AD-sym+iter | timeout | memory preflight (estimated host 3.80 GB > 2 GiB), not run |

Compact Nester-7 was run by a driver that was never committed (`.cache/nester-compact-serial/driver.py`). `scripts/nester_compact_fixed.py` replaces it: it derives the manifest entry from the fixture (it reproduces compact Nester-7's sizes and caps exactly), then runs the Zielonka reference and each fixed pair through `family_benchmarks.measure()`, which applies the same worker, native verification and winner cross-check.

## Branch contents

Code (part A, plus two support changes):

- `scripts/kt_heatmap.py`, `jupyter-examples/kt_maps.py`, `tests/test_kt_heatmap.py`: the four backends and their replay validation.
- `scripts/kt_heatmap.py --knor-sha256`: accept another build of the pinned knor source and record both digests.
- `scripts/nester_compact_fixed.py`: fixed-pair driver for generated compact Nester games.
- `tests/test_notebooks.py`: expect the new compact Nester-8 fixture.

Data: the two `*-extra.jsonl` journals, the Nester-8 fixture, its provenance and winner bitset, and the two Nester recordings. The checkpoint commits are intermediate states of the Nester recordings, pushed so another machine could follow progress. No file stores an absolute path from this machine.
