# Final host pairs on Keiren and SYNTCOMP

Notebook 12 reads `keiren.jsonl` and `syntcomp.jsonl` offline. The campaign allowed 60 s per game and backend, with two jobs at a time and 2 GiB per solver. If a campaign file is missing, the notebook labels the five-second smoke sample separately.

These commands check the committed rows and print the outcome counts from the repository root.

```sh
python3 scripts/kt_heatmap.py --set keiren --validate
python3 scripts/kt_heatmap.py --set syntcomp --validate
```

Full coverage requires one outcome per game on each of the four backends. A game stopped during preparation still has an outcome. The validator exits unsuccessfully for missing outcomes, a torn row or a winner contradiction.

## Launch from the repository root

The heat-map binaries use the source revision and host-diagnostics patch of the CABP native-new build. To reproduce them, choose a **fresh** output directory. The builder stamps the binaries with the source commit, combined patch digest and executable digest. The following command builds the two targets with one compiler job.

```sh
nice -n 19 systemd-run --user --scope -q -p MemoryMax=2G timeout -k 2 110 \
  env CC=/usr/bin/gcc CXX=/usr/bin/g++ python3 scripts/build_family_tools.py local \
  --revision 4936190fc865ad61db35fc3f9ed65bdbc5d11774 --host-diagnostics \
  --heatmap-stats --destination .cache/cabp/native-new-kt-stats
```

With the staged build, run these campaigns **one at a time**. Each solver, local reference, conversion and metadata subprocess has its own 60-second and 2 GiB address-space limit. The enclosing scope limits the whole campaign to 2 GiB. Backend time includes launch, input parsing, solving, verification and writing statistics. The CLI skips all DOT output, including intermediate PM shaving rounds.

```sh
nice -n 19 systemd-run --user --scope -q -p MemoryMax=2G \
  python3 scripts/kt_heatmap.py --set keiren --jobs 1 --scratch-mib 4096 --output .cache/kt-heatmap/keiren-1job.jsonl
nice -n 19 systemd-run --user --scope -q -p MemoryMax=2G \
  python3 scripts/kt_heatmap.py --set syntcomp --jobs 1 --scratch-mib 4096 --output .cache/kt-heatmap/syntcomp-1job.jsonl
```

Use `--games REGEX`, `--max-games N` and `--backends NAME ...` to select a subset. The cap takes the N matching catalog paths with the lowest SHA-256 digests. The same filter and cap select the same games on resume, including when a Keiren archive is unavailable. For a short run, add `timeout -k 2 105` before `python3` and use `--seconds 5 --output PATH`. Use `--build-dir` to select another stamped build. Before opening the dataset, the collector runs each pinned solver command on a local one-vertex game and checks the winner, statistics and empty stdout. The header pins both binaries, commands, dataset, collector sources, machine, worker count and budgets.

| Backend | Search |
| --- | --- |
| `lifting` | AD full host |
| `pm-strahler` | PM default queue starting at (1,1) |
| `lifting-adaptive+iter` | AD `--adaptive-t --iter-shave` with K = min(H, t+1) for each player |
| `pm-strahler-adaptive+iter` | PM `--iter-shave --search=lexicographic` starting at (1,0) |

Both players run with verification enabled. Initial shaving and compression are off. AD uses the Keiren host-leaf limit. PM requests SIMD with native fallback. Each completed game contributes at its last productive pair, including vertices won by attraction. The cell uses the larger effective player bound and shared t. AD retains the original host heights throughout shaving. `parameters` records each player's terminal bounds and `pairs_used` records distinct iterative pairs in order of first visit. A non-completion has a null final pair.

## Input and winner checks

- **Keiren.** The range reader streams one compressed member of the Figshare v1 archives at a time. The pinned results CSV supplies graph dimensions and published start winners. Missing dimensions use a separately capped metadata pass. If that pass fails on a Keiren PG, its diagnostic is recorded and the backends can still attempt the game. Before extraction, the collector skips games whose two adjacency arrays, offset arrays and vertex table already require the full address-space budget. It skips both AD methods and local Zielonka when the number of distinct priorities and the maximum priority's parity prove the compact maximum exceeds 1024. The 1,037-game index establishes 20 input-memory skips on the 64-bit build and 115 additional AD depth skips. Each skip contributes an outcome to the requested backend's denominator. [Keiren v1](https://doi.org/10.6084/m9.figshare.6004130.v1)
- **SYNTCOMP.** The collector verifies the v2026 ZIP digest and hashes the extracted eHOA. Five of its 484 members declare an acceptance type the pinned Knor rejects. Each receives an `unsupported acceptance` outcome. On supported inputs, Knor's zero exit is followed by a check of the vertex count, complete records, ordered dense IDs and successor ranges. Only then is the PG hashed and published for solving. [v2026 release](https://github.com/SYNTCOMP/benchmarks/releases/tag/v2026)
- **References.** The two `FLCTLStarLimitClosuren=1` variants use the documented upstream Oink start winner and Even/Odd counts, with the original published Boolean retained in the game checkpoint as `published_start`. Other Keiren games use the published start winner when available. All other inputs use a local verified Zielonka reference when feasible. [Keiren winner discrepancies](../../../KEIREN.md)
- **Maps.** The reader directly compares the start winner and both region sizes across all completed backends on the same PG hash. A disagreement with an applicable reference or between any two completions excludes the whole game's completions from all six maps. Raw pairs, winners and references remain in the journal and the notebook's contradiction table. Peer-only agreement and unchecked solitary completions have separate counts. These checks cover start winners and cardinalities. Vertex-by-vertex agreement is unmeasured.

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
