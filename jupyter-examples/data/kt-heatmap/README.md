# Universal AD caps and search endpoints on Keiren and SYNTCOMP

The commands in each journal header belong to its pinned binaries. On newer
binaries the collector adds `--no-iter-shave` to plain AD and plain PM runs,
including plain PM with prefix floors. Offline validation reads the recorded
commands directly.

Notebook 12 reads six full-set journals and one priority-depth supplement per dataset offline. Each allowed 60 s and 2 GiB per solver run. The full-set journals used two concurrent jobs except for both Zielonka runs and the Keiren AD-sym/SCC run, which used one job. Both supplements used one job. If a main journal is missing, the notebook labels the five-second smoke sample separately. [Keiren main](keiren.jsonl) · [SYNTCOMP main](syntcomp.jsonl)

Plain AD (`lifting`) runs once on the universal host without searching. For a game with N vertices it sets
`t = floor(log2 N)` and chooses `K = min(H, t+1)` for each player's priority-derived
height H. The recorded k is the larger of those two caps. All 461 Keiren and 213
SYNTCOMP completions satisfy both formulas. Of the 288 plain-AD completions with
t above 8, 258 have k of 1 or 2. The largest caps occur on different games.
The sole t=23 occurs at k=1, and all four k=6 completions use t=8. Notebook 12 shows
these caps separately. [AD host selection](../../../src/ad_lift_solve.c#L558-L595)

The extra journals cover AD adaptive, PM lexicographic and AD-sym lexicographic with and without iterative shaving. The AD-sym pair ran on the same machine. The AD adaptive comparison uses the unshaved run from the extra journal and the shaved run from the main journal. Those machines differ, so timings and near-deadline solved counts are comparable only within a journal. [Keiren extra](keiren-extra.jsonl) · [SYNTCOMP extra](syntcomp-extra.jsonl)

The skip-chain-tab journals used solvers from `106aae8` with `--search=skip-chain-tab --iter-shave` on the same Core i7-11850H as the extra runs (16 CPUs, 15.3 GiB RAM). AD and PM solved 864 and 981 Keiren games, respectively, and 365 and 444 SYNTCOMP games. The AD-minus-PM maps use games recorded for both backends in each skip-chain-tab journal. The comparison with adaptive + iter on the main machine (4 CPUs, 7.6 GiB RAM) gives solved counts only. [Keiren skip-chain-tab](keiren-skip-chain-tab.jsonl) · [SYNTCOMP skip-chain-tab](syntcomp-skip-chain-tab.jsonl)

The extra and skip-chain-tab SYNTCOMP runs recorded the rebuilt Knor digest with `--knor-sha256`. Knor converted `parity/jgame_90_500.ehoa` in 3.6 s for skip-chain-tab after hitting its 2 GiB limit in the main and extra runs, reducing conversion failures from 14 to 13.

At `845598c`, `scripts/kt_heatmap.py` recorded `lifting-sym-skip-chain-tab+iter` and `lifting-skip-chain-scc+iter` with `--seconds 60 --scratch-mib 2048`. The two-job Keiren collection was stopped twice by the out-of-memory killer under this machine's shared memory limit, so Keiren was recorded with one job. The journal covers all 1,037 games. SYNTCOMP covered all 484 games with `--jobs 2`. Both journals have zero winner contradictions. The earlier AD skip-chain-tab journals predate #55 and #58 and ran on another machine, so comparisons across these recordings use endpoints only. [Keiren AD-sym and SCC](keiren-sym-skip-chain-scc.jsonl) · [SYNTCOMP AD-sym and SCC](syntcomp-sym-skip-chain-scc.jsonl)

After #64 removed the 1,024-priority limit, `kt_heatmap.py --only-skipped-in` collected both backends’ skipped pairs for 115 Keiren games and 58 SYNTCOMP games on build `cc5058e` with `--seconds 60 --jobs 1`. Each supplement pins its original journal by SHA-256. Notebooks 08 and 12 replace only the matching `priority depth limit` outcomes when loading the data. Validation found zero winner disagreements. Timings across builds are not directly comparable. [Keiren depth supplement](keiren-sym-skip-chain-scc-deep.jsonl) · [SYNTCOMP depth supplement](syntcomp-sym-skip-chain-scc-deep.jsonl)

| Set | Backend | Supplement solved | Supplement timeout | Merged solved / games |
| --- | --- | ---: | ---: | ---: |
| Keiren | `lifting-skip-chain-scc+iter` | 82 | 33 | 950 / 1,037 |
| Keiren | `lifting-sym-skip-chain-tab+iter` | 108 | 7 | 970 / 1,037 |
| SYNTCOMP | `lifting-skip-chain-scc+iter` | 32 | 26 | 401 / 484 |
| SYNTCOMP | `lifting-sym-skip-chain-tab+iter` | 29 | 29 | 394 / 484 |

The 4-CPU, 7.6 GiB machine ran the opt-in backends from #67 on build `f377aa8` with the host-diagnostics patch. The collector used `--backends zielonka zielonka-sym --seconds 60 --jobs 1` and 2 GiB per solver. Each journal covers its full release. Collector validation found zero winner disagreements. [Keiren Zielonka](keiren-zielonka.jsonl) · [SYNTCOMP Zielonka](syntcomp-zielonka.jsonl)

| Set | Games | `zielonka` solved | `zielonka-sym` solved |
| --- | ---: | ---: | ---: |
| Keiren | 1,037 | 985 | 986 |
| SYNTCOMP | 484 | 384 | 389 |

The search endpoint is the pair (k,t) that completed the run. Each heat-map cell counts games with that search endpoint.

| Backend | Search |
| --- | --- |
| Plain PM (`pm-strahler`) | The recorded `pg2pmdot` default uses an Oink-style ratio-ordered best-first queue starting at (1,1). After an incomplete solve it queues (k+1,t) and (k,t+1) within the caps. Every pair starts cold on the whole game, without shaving. The first successful pair in queue order is a whole-game witness. [Search loop](../../../src/pm_solve.c#L100-L217) · [Queue ordering](../../../src/parameter_queue.h#L35-L103) |
| AD+iter (`lifting-adaptive+iter`) | `--adaptive-t --iter-shave` searches only t, starting at 0. Each player's original height H gives K = min(H, t+1). The k axis shows the larger derived K. [Host selection](../../../src/ad_lift_solve.c#L425-L448) · [Shaving loop](../../../src/ad_lift_solve.c#L713-L844) |
| PM+iter (`pm-strahler-adaptive+iter`) | `--search=lexicographic --iter-shave` starts at (1,0) and repeats productive pairs. When shaving stalls it advances t at fixed k, moving to (k+1,0) after the t cap. [PM search loop](../../../src/pm_solve.c#L100-L204) |
| Zielonka (`zielonka`, opt-in) | `pg2adot --algorithm=zielonka --format=stats` reads the PG on stdin. The collector times a separate run even when local Zielonka supplied the reference. |
| Symmetric Zielonka (`zielonka-sym`, opt-in) | `pg2adot --algorithm=zielonka-sym --format=stats` reads the same input with the symmetric solver. |

Use `--backends zielonka zielonka-sym` to collect both timings. Include `zielonka-sym` when creating the journal to pin its command. Both use the Keiren algorithms without preprocessing and record wall time, peak RSS, outcome, start winner and winning-region sizes under the usual limits. Their host parameters and search endpoints are null.

With shaving, wins and their attractors carry forward. The search endpoint marks the end of the successful search prefix. One Keiren PM+iter run visited (1,21) before finishing at (2,1). On Nester-3 it visited (2,11) and finished at (3,3). Fixed-pair sufficiency on the original game requires a separate check. A run that finishes at its first pair, (1,0), used that pair throughout. [Collector’s search endpoint calculation](../../../scripts/kt_heatmap.py#L177-L240)

A lower bound on k would require verified partial results for the smaller k values, each tested on the original game at (k, t_max) under the same shaving policy. The campaign does not record these fixed-pair checks. A timeout rules out no pair. [Fixed-k host embeddings](../../../docs/host-monotonicity.md)

| Search endpoints (max k and max t separately) | Keiren k | Keiren t | SYNTCOMP k | SYNTCOMP t |
| --- | ---: | ---: | ---: | ---: |
| Plain PM | 4 | 9 | 4 | 7 |
| AD+iter | 2 | 2 | 3 | 3 |
| PM+iter | 3 | 6 | 2 | 6 |

The next table covers the same completed games and reports each coordinate’s largest visit. The two maxima can occur on different games or rounds. For AD+iter and PM+iter we use `pairs_used`. Plain AD uses its universal caps throughout. For plain PM we replay the ratio queue through each recorded search endpoint because the journal omits earlier pairs.

| Visited hosts | Keiren max k | Keiren max t | SYNTCOMP max k | SYNTCOMP max t |
| --- | ---: | ---: | ---: | ---: |
| Plain AD | 6 | 23 | 5 | 13 |
| Plain PM (queue replay) | 4 | 9 | 4 | 7 |
| AD+iter | 2 | 2 | 3 | 3 |
| PM+iter | 3 | 21 | 2 | 20 |

Only the two Keiren encodings of nine-disk Towers of Hanoi reach t above 8 in
plain PM. Both finish at (2,9), with depth 1 for both players. Each player counts
one priority. The finite measure then works as a counter with one leading zero
and up to t additional bits, or 2^(t+1) − 1 possible ranks. A shortest nine-disk
transfer takes 511 moves. The recorded Even trees occupy 513 distinct ranks in
the PGSolver game and 514 in the model-checking game. The t=8 host has only 511.
[PM lift](../../../src/pm_lift.c) · [Canonical bitstrings](../../../docs/host-monotonicity.md#constructing-the-embedding) ·
[PGSolver tree counts](../../../keiren/pgsolver-5.md) · [Model-checking tree counts](../../../keiren/modelchecking-3.md)

Run these commands from the repository root or the extracted notebook ZIP to check the recorded rows and print the outcome counts.

```sh
python3 scripts/kt_heatmap.py --set keiren --validate
python3 scripts/kt_heatmap.py --set syntcomp --validate
data=data/kt-heatmap
if [ -d jupyter-examples ]; then data=jupyter-examples/$data; fi
for set in keiren syntcomp; do
  python3 scripts/kt_heatmap.py --set "$set" --validate --output "$data/$set-extra.jsonl" \
    --backends lifting-adaptive pm-strahler-lexicographic lifting-sym-lexicographic lifting-sym-lexicographic+iter
  python3 scripts/kt_heatmap.py --set "$set" --validate --output "$data/$set-skip-chain-tab.jsonl" \
    --backends lifting-skip-chain-tab+iter pm-strahler-skip-chain-tab+iter
  python3 scripts/kt_heatmap.py --set "$set" --validate --output "$data/$set-sym-skip-chain-scc.jsonl" \
    --backends lifting-sym-skip-chain-tab+iter lifting-skip-chain-scc+iter
  python3 scripts/kt_heatmap.py --set "$set" --validate --output "$data/$set-sym-skip-chain-scc-deep.jsonl"
  python3 scripts/kt_heatmap.py --set "$set" --validate --output "$data/$set-zielonka.jsonl" \
    --backends zielonka zielonka-sym
done
```

Full-set validation requires one outcome per release member for each selected backend. Supplement validation checks the exact game/backend pairs listed in the supplement header. The validator takes Keiren IDs from the release results CSV and SYNTCOMP IDs from the [.ehoa member list](syntcomp-v2026-members.txt) extracted from the digest-verified v2026 ZIP. A game stopped during preparation still has an outcome. The validator exits unsuccessfully for missing outcomes, a torn row or a winner contradiction.

## Launch from the repository root

The main journals use the source revision and host-diagnostics patch of the CABP native-new build. The extra journals use unpatched solvers from `b02d900`. To reproduce the main binaries, choose a **fresh** output directory. The builder stamps the binaries with the source commit, combined patch digest and executable digest. The following command builds the two targets with one compiler job.

```sh
nice -n 19 systemd-run --user --scope -q -p MemoryMax=2G timeout -k 2 110 \
  env CC=/usr/bin/gcc CXX=/usr/bin/g++ python3 scripts/build_family_tools.py local \
  --revision 4936190fc865ad61db35fc3f9ed65bdbc5d11774 --host-diagnostics \
  --heatmap-stats --destination .cache/cabp/native-new-kt-stats
```

The main journals used collector revision `e942d14`. From a checkout at that
revision with the staged build, the campaign ran Keiren then SYNTCOMP under
these settings (use a fresh output when reproducing it).

```sh
for set in keiren syntcomp; do
  nice -n 19 systemd-run --user --scope -q -p MemoryMax=5G -p TasksMax=64 \
    python3 scripts/kt_heatmap.py --set "$set" --seconds 60 --jobs 2 --scratch-mib 4096 \
    --output ".cache/kt-heatmap/${set}-2jobs.jsonl"
done
```

The following serial recipe starts a separate experiment with the current
collector. Resume requires the original collector hashes and matching header settings.
Run the two commands one at a time. Each solver, local reference, conversion and metadata subprocess has its own 60-second and 2 GiB address-space limit. The enclosing scope limits the whole campaign to 2 GiB. Backend time includes launch, input parsing, solving, verification and writing statistics. The CLI skips all DOT output, including intermediate PM shaving rounds.

```sh
nice -n 19 systemd-run --user --scope -q -p MemoryMax=2G \
  python3 scripts/kt_heatmap.py --set keiren --jobs 1 --scratch-mib 4096 --output .cache/kt-heatmap/keiren-1job.jsonl
nice -n 19 systemd-run --user --scope -q -p MemoryMax=2G \
  python3 scripts/kt_heatmap.py --set syntcomp --jobs 1 --scratch-mib 4096 --output .cache/kt-heatmap/syntcomp-1job.jsonl
```

Use `--games REGEX`, `--max-games N` and `--backends NAME ...` to select a subset. The cap takes the N matching catalog paths with the lowest SHA-256 digests. The same filter and cap select the same games on resume, including when a Keiren archive is unavailable. For a short run, add `timeout -k 2 105` before `python3` and use `--seconds 5 --output PATH`. Use `--build-dir` to select another stamped build. Before opening the dataset, the collector runs each pinned solver command on a local one-vertex game and checks the winner, statistics and empty stdout. The header pins both binaries, commands, dataset, collector sources, machine, worker count and budgets.

Both players run with verification enabled. Initial shaving and compression are off. AD uses the Keiren host-leaf limit. PM requests SIMD with native fallback. The cell uses the larger effective player k and shared t. `parameters` records each player's terminal bounds and `pairs_used` records distinct iterative pairs in order of first visit. A non-completion has a null final pair.

## Input and winner checks

- **Keiren.** The range reader streams one compressed member of the Figshare v1 archives at a time. The pinned results CSV supplies graph dimensions and published start winners. Missing dimensions use a separately capped metadata pass. If that pass fails on a Keiren PG, its diagnostic is recorded and the backends can still attempt the game. Before extraction, the collector skips games whose two adjacency arrays, offset arrays and vertex table already require the full address-space budget. The published journals also skipped AD and local Zielonka when the compact maximum provably exceeded 1024. The 1,037-game Keiren index yielded 20 input-memory skips on the 64-bit build and 115 additional AD depth skips. New builds can collect these pairs in a separate journal with `--only-skipped-in`. [Priority depth and backfill instructions](../../../docs/developing.md#priority-depth-and-heat-map-backfills) Each skip contributes an outcome to the requested backend's denominator. [Keiren v1](https://doi.org/10.6084/m9.figshare.6004130.v1)
- **SYNTCOMP.** The collector verifies the v2026 ZIP digest and hashes the extracted eHOA. Five of its 484 members declare an acceptance type the pinned Knor rejects. Each receives an `unsupported acceptance` outcome. On supported inputs, Knor's zero exit is followed by a check of the vertex count, complete records, ordered dense IDs and successor ranges. Only then is the PG hashed and published for solving. [v2026 release](https://github.com/SYNTCOMP/benchmarks/releases/tag/v2026)
- **References.** The two `FLCTLStarLimitClosuren=1` variants use the documented upstream Oink start winner and Even/Odd counts, with the original published Boolean retained in the game checkpoint as `published_start`. Other Keiren games use the published start winner when available. All other inputs use a local verified Zielonka reference when feasible. [Keiren winner discrepancies](../../../KEIREN.md)
- **Maps.** The reader directly compares the start winner and both region sizes across all completed backends on the same PG hash. A disagreement with an applicable reference or between any two completions excludes the whole game's completions from the cap table and all search maps. Raw pairs, winners and references remain in the journal and the notebook's contradiction table. Peer-only agreement and unchecked solitary completions have separate counts. These checks cover start winners and cardinalities. Vertex-by-vertex agreement is unmeasured.

## Checkpoints, scratch and retries

Repeat a command with the same output to resume. A lock serializes writers. The collector syncs one game preparation record, its reference and each backend result separately. A backend row identifies its game attempt and PG digest. Restart reuses a saved reference and validates the PG before solving missing rows. A lost scratch file or a later addition of another backend can require re-extraction or reconversion. The collector enforces both previously recorded input hashes.

If a previously verified PG cannot be restored, the journal records the failure and the pending backend names. The existing measurements and reference stay active. An ordinary resume can fill missing rows when the restored PG matches its recorded digest.

After an initial preparation failure, ordinary resume fills missing failure rows from that checkpoint. Add `--retry-failed` to retry preparation or to retry a failed reference or selected backend against the pinned PG. A new reference applies to all measurements for that attempt. Only a retry of failed initial preparation starts a new game attempt. Completed and partial measurements, unsupported acceptance and proven resource skips retain their outcomes. The journal keeps the raw history and discards a torn last line on resume. Schema 1 recordings can still be read offline and carry their original DOT timing. Collection uses schema 2.

A Keiren archive that fails to open or list gets an `archive_error` record. The collector processes later archives, then exits with an incomplete-campaign error. Resume checks the archives again.

`--scratch-dir PATH` chooses the scratch filesystem (default `.cache/kt-heatmap/scratch`). Each recording has its own workspace keyed by output path. The default 4,096 MiB budget covers staged executables, the current member, converted PG and diagnostic files. Extraction checks before each write. Native output files share the remaining budget through hard file-size limits. The collector reserves 64 MiB of filesystem headroom when allocating scratch. An interrupted member's input can survive for restart. Normal completion removes the workspace. Keep the 129,237,265-byte release ZIP under `.cache/kt-heatmap/` and allow space for the append-only recording. Size and free-space checks also bound a fresh ZIP download.

Four 60-second backends on one worker give solver-only upper bounds of 69 h 08 min for Keiren and 32 h 16 min for SYNTCOMP before resource skips. References, conversion, validation, extraction and downloads add time. Full-campaign runtime and peak scratch usage remain unmeasured.

## Shipped smoke selections

Use a fresh output when reproducing the five-second samples. The Keiren sample predates hash-based sampling. Its five members match `--games '^mlsolver/games/CTLStarBinaryCountern=([12](_compact)?|3)\.gm$'`. The SYNTCOMP sample uses the following member filter.

```sh
--games '^parity/(aut1|Button\.tlsf|starve|ltl2dba24\.tlsf|lilydemo13\.tlsf|Increment\.tlsf)\.ehoa$'
```
