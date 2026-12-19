# Lean proofs for Strahler PM and symmetric AD lifting

The [AD-sym proof](#symmetric-ad-lifting) covers one fixed pair of ordered hosts with adjacent root levels. It proves exactness after continuation and soundness of both reported regions.

## Soundness of bounded prefix floors

For either player and every effective Strahler host, the two-step floor and TOP seeds from earlier opponent dominions and attractors reach the cold least labelling μ of the current total residual game. `Strahler.known_wins_worklist_exact` derives the seed bound and gives exactness for a sweep followed by predecessor notifications. `known_empty_after_shave` justifies reusing an empty pass after opponent attractor removal on the same host. Both names are relative to `PrefixFloors`. [Attractor.lean](PrefixFloors/Attractor.lean)

## Check

From the repository root on the shared machine, run

```sh
~/.local/bin/capped -m 3G -t 64 proofs/check.sh
```

On a CI runner with elan, run `proofs/check.sh`. The project pins Lean 4.35.0, has no external package dependencies, and treats warnings as errors. The script builds serially and audits the transitive axiom dependencies of every library declaration, including private and generated declarations. It prints the dependencies it found and accepts only `propext`, `Classical.choice`, and `Quot.sound`. [check.sh](check.sh) · [AuditAxioms.lean](AuditAxioms.lean)

## Model and implementation boundary

- A pass fixes the player P. `Game.owned v` means that P owns v. Each active vertex has an active successor. All extrema and edge checks filter by the active set. The mathematical state extends the residual labelling by bottom outside that set. Comparisons with C concern the active coordinates.
- A finite chain with ℓ leaves uses ranks `Fin (ℓ + 1)`. The first leaf has rank 0 and TOP has rank ℓ. For U(k,t,h), the generator takes `m = k−1`, `e = h−k` and budget `t`. Thus `depth = m+e = h−1`. Every choice of these natural numbers is a legal effective host, including depth zero. The U/V recurrence enumerates the words read by the oracle. Bits 0 and 1 are encoded by symbols 0 and 2, with symbol 1 ending each component. Lexicographic comparison then implements `0 < end < 1`. [Canonical host description](../docs/host-monotonicity.md) · [stree.c](../src/stree.c) · [Oracle](../tests/test_bounded_strpm.py)
- A positional strategy chooses a legal active successor. Against any positional response the play is a lasso. Its winner is the parity of the greatest priority on the repeating cycle. Lean proves that the finite vertices of a valid labelling form a dominion for the pass player. Switching the player preserves the residual graph and priorities. An opponent winning strategy excludes **every** valid current labelling finite at its start, including labellings with TOP elsewhere. [Parity.lean](PrefixFloors/Parity.lean)
- The model starts the known set empty. Adding an earlier opponent dominion and attracting its union with previous wins preserves the TOP seed bound on every host in that residual. For an incremental shave, Lean constructs the induced total game and compares least labellings on the same host. This proves the shortcut from a previous empty pass and composes across successive opponent shaves. [Attractor.lean](PrefixFloors/Attractor.lean)
- The implementation boundary is C conformance. The scalar and SIMD traces must start at the modelled seed, take inflationary steps bounded by full lifts, check every active constraint in the sweep, and recheck constraints whose requirements rise. Each outgoing edge of an opponent vertex contributes a constraint. The return argument counts pending work through the sweep and queue. C must also implement the model's ranks, active edges and ownership, return the finite region of each pass, accumulate and remove the specified attractors, and reuse an empty pass only under the same-host, opponent-only shave guard. Lean checks the mathematical implications and the compact floor edit. The C control flow, bitsets, memory operations, and packing remain outside the proof. [Worklist.lean](PrefixFloors/Worklist.lean) · [pm_solve.c](../src/pm_solve.c) · [pg_attractor.c](../src/pg_attractor.c)

## Theorem map

The section and paragraph descriptions below refer to [Bounded prefix floors for Strahler PM](../docs/pm-prefix-floors.md). Names are relative to `PrefixFloors`, `PrefixFloors.Strahler` for the host, or `PrefixFloors.Counterexample` for the example. Private supporting results are grouped with the claims they establish.

### Order and progress in one pass

| Lean theorems | Paragraph and claim | Corresponding implementation |
| --- | --- | --- |
| `tag_sorted`, `fork_sorted`, `v_sorted`, `leaves_sorted` | “Finite labels are its leaves in left-to-right order.” Each generated U/V branch is strictly ordered. | `stree_leaf_stream`, `stree_leaf_label`, `pm_compare` |
| `cut_mono`, `transition_mono`, `transition_top` | “Write T(q,x) for the first leaf.” The first acceptable truncated word gives a monotone transition and TOP is absorbing. `retained` counts j+1 components, with zero for the empty cutoff. | `priority_index`, `progress`, `strpm_successor`, `strpm_truncate`; oracle `least_labels` |
| `extremum_mono`, `le_minimum`, `le_maximum`, `Game.requirement_mono` | “At a P-owned vertex.” Min or max over active successors preserves pointwise order. | `lift_vertex`, `strpm_simd_lift` |
| `valid_iff_fixed`, `exists_least`, `mu_valid`, `mu_least` | “The cold least labelling μ.” A cold full sweep iterated to stability constructs the least valid labelling, equivalently the least fixpoint of the inflationary lift. | `pm_lift`, `pm_lift_pass`; oracle `least_labels` |

### Local floor (a)

| Lean theorems | Paragraph and claim | Corresponding implementation |
| --- | --- | --- |
| `zeros_zero`, `zeros_succ`, `zero_budget`, `v_first`, `leaves_first`, `leaves_chain` | “If k=1 or t=0.” The chain has one leaf. On a branching host, bottom exhausts the non-leading budget at the root. | `stree_leaf_stream`, initialization in `pm_lift_pass`; oracle `leaves` |
| `v_first_two`, `leaves_first_two`, `second_eq_top_iff_chain` | “The next root string.” The second leaf has the parent root string and the least completion of its suffix. Rank one is TOP exactly on a chain. | `apply_prefix_floors`, `stree_leaf_label` |
| `storage_empty`, `storage_zeros`, `storage_second` | “In PMMeasure storage.” Dropping the last entry for k=2, or setting the level at offset t to 1 for k>2, gives the used entries of the second leaf. On a chain the TOP marker determines the result, including for the legacy dummy string. | Initialization in `pm_lift_pass` and the two finite edits in `apply_prefix_floors` |
| `strict_bottom`, `strict_progress` | “A strict step from any finite successor.” H1 holds at every cutoff, including the empty one. | `progress`, `strpm_successor` |
| `different_root`, `second_fixed`, `nonstrict_second`, `host_facts` | “With a nonempty cutoff.” A retained root distinguishes the first two leaves. On a chain the same equality follows from the TOP transition. This proves H2. | `priority_index`, `strpm_truncate`, cutoff test in `apply_prefix_floors` |
| `strict_bound`, `local_floor_below` | “Start with all vertices at b.” The first marks satisfy the bound. The second marks test all or some **first-step** marks at active successors. The resulting floor lies below every valid labelling, including μ. | `inherits_floor`, `apply_prefix_floors` |

### Exactness across seeds and shaves

| Lean theorems | Paragraph and claim | Corresponding implementation |
| --- | --- | --- |
| `Game.play_lasso`, `finite_wins`, `finite_dominion` | On the measure strategy's cycle, all edges preserve or decrease the prefix at the highest priority. An opposite-parity maximum would force strict decrease. | Finite region returned by the earlier opponent pass |
| `opponent_winning_certified`, `certified_iff_top` | A positional opponent win in the same residual excludes every valid current labelling finite at v, hence μ(v)=TOP. | Switching players in `pm_solve` |
| `dominion_opponent_wins`, `accumulate_wins`, `previous_pass_attr_top`, `combined_seed_below` | Union with previous wins and the attractor's one/all successor rules preserve TOP. Taking the maximum with the local floor stays below μ. | `pg_accumulate_wins`, `pg_attractor_through`, seed installation in `pm_lift_pass` |
| `least_le_after_shave`, `known_empty_after_shave` | Extending the new labelling by TOP gives old μ ≤ new μ on survivors. An empty pass remains empty on the same host after opponent shaves. | `empty_valid`, `empty_at` and `known_empty` in `pm_solve` |
| `run_increases`, `coordinate_stable`, `eventually_constant`, `fair_run_valid` | “At termination all constraints hold.” Each coordinate increases only finitely often. Weak fairness services every continuously enabled vertex, so the stable state is valid. | Full lifts in `lift_vertex` and `strpm_simd_lift` |
| `run_bounded`, `fair_seed_exact`, `prefix_floors_exact` | “Each lift is inflationary.” Any fair order reaches μ in finitely many steps from a seed below μ. The concrete instance installs the combined seed for the pass. | `pm_lift_pass`; reinstantiate after removal in `pm_solve` |
| `edge_le_requirement`, `maximum_le`, `valid_of_edges`, `worklist_exact`, `prefix_floors_worklist_exact`, `known_wins_worklist_exact`, `worklist_drains` | “The initial sweep” and “predecessor notifications.” A maximum update may inspect just the notifying edge. Sweep and notification coverage give terminal validity, and finite pending work drains after the last increase. | Targeted updates in `lift_vertex` and `strpm_simd_lift`, sweep and dirty stack in `pm_lift_pass` |

The lower-level fair-lift and worklist theorems accept a per-vertex certificate directly. The dominion and attractor theorems supply that certificate for earlier wins on the same residual, even if the earlier host was different. The shortcut comparison fixes the player, priorities, and host. [Host.lean](PrefixFloors/Host.lean) · [Parity.lean](PrefixFloors/Parity.lean) · [Attractor.lean](PrefixFloors/Attractor.lean)

### Cumulative prefix count (b)

`three_leaves`, `cycle_iff`, `least_labels`, and `cumulative_exceeds_least` verify the paragraph beginning “Take three vertices.” Only vertex 0 lies on a cycle. The cold ranks at vertices 0, 1, 2 are 0, 1, 0. Counting on the unique play from 2 and applying both caps selects rank 1, strictly above μ(2). The instance uses kernel `decide` and the same host, transition, and least-labelling definitions as the general theorem. The dropped proposal has no C function. [Counterexample.lean](PrefixFloors/Counterexample.lean)

## Symmetric AD lifting

For [`lifting-sym`](../ALGOS.md#symmetric-lifting-lifting-sym) (Algorithm 9), fix a total active game and one ordered host per player. Let P own the vertices marked by `Game.owned` and have the lower root at level h. Assume all active priorities are at most h and Q's root is at **h + 1**. P may be Even or Odd. The hosts may have different shapes and may leave vertices unresolved.

`symmetric_exists` constructs a finite recursive trace. For every such trace, `symmetric_bounds` bounds both raw labellings by their respective global cold least solutions. `symmetric_terminal` proves exactness as soon as both failure sets are empty. `symmetric_rounds` proves the round schedule reaches those solutions, and `symmetric_exact` allows separate fair schedules.

The conclusion `CertifiedPair` gives two valid labellings, two positional dominions, their classical decompositions, and the separator bounds. P's finite region lies in the separator and Q's lies outside it. Thus the regions are disjoint. A vertex at TOP for both remains unresolved. The separator alone carries no winning claim. [Symmetric.lean](PrefixFloors/AD/Symmetric.lean)

### AD model and proof route

- `Tree` describes the flattened host by ranks in `Label l`. The order at level d is the regular head (priority d), the lazy tail (priorities below d), then each child core followed by its lazy side. Children drop two levels. A non-root side accepts priorities at most d + 1 for its own node of level d. The root side is TOP and always passes. The tail of a level-zero node accepts nothing.
- `Check` at a head needs one successor below its side at a player vertex and all successors there at an opponent vertex. At a lazy rank i the player must force a label below i through labels at most i. An opponent edge out of the safe set still counts. `Valid` adds priority compatibility. `completion` is the least globally valid majorant of a seed and `cold` starts with rank zero, seeking the first compatible rank where necessary. Inactive coordinates of the symmetric run are extended by zero.
- For each player the recursion maintains a local boundary condition. At a vertex owned by that player, every edge leaving the current domain ends at a current label at or beyond that player's side. Totality supplies an internal reply at opposing vertices. Thus a player cannot force earlier labels before crossing its cut. The same edge bound holds for the global least labelling. Its tests **strictly below the cut** survive restriction to the current domain once the lower bound is established. This is the `Window` used for transfers and repair.
- At a child, P cannot force escape from Q's restricted least core. After removing the escaping attractor, P's boundary follows from the trap condition and Q's from the raised labels outside the child. After return the roles reverse. The Q-attractor of the returned separator is taken in the suspended caller's remainder. Outside it the previous Q side advances, so the next child has the required lower bound. The loop allows equality at either side. A new call requires strict membership on its lower side.
- Any valid labelling gives a dominion. Exact removal sets use **cold leastness**. An extra vertex in a lazy fibre's target attractor could be lowered into that fibre, contradicting leastness. Conversely an encoded classical decomposition on an opponent trap gives valid labels and the cold solution covers it.

For example, take `0 2 0 0; 1 0 0 0;` and Even's level-2 root with a level-zero child. Putting vertex 0 at the root head and vertex 1 at the child head passes both tests. The full top attractor contains both vertices, although the head and tail together contain only vertex 0. This valid seed is its own completion.

### AD theorem map

Names are relative to `PrefixFloors.AD`. The proof reuses `Game`, `State`, `Below`, finite fair-run convergence, `Game.play_lasso`, `Game.swap` and `Dominion` from the existing project. Strategies and max-parity outcomes have the positional meaning in [Parity.lean](PrefixFloors/Parity.lean).

| Lean theorems | Claim | Corresponding implementation |
| --- | --- | --- |
| [`Blocks.locate`, `inside`, `core_priority`, `core_nested`, `core_membership`, `core_no_reentry`](PrefixFloors/AD/Tree.lean) | Child blocks tile the interval after the tail. Regular exits are nested. With the lower bound, only the strict upper test remains. Increasing labels cannot re-enter after exit. | `build_nodes`, `build_shape`, `number_positions`, `compare`, `in_core` |
| [`Reach.induct`, `Reach.step`, `opponent_attr_iff`, `rest_trap`, `attr_avoids`, `ambient_reach`](PrefixFloors/AD/Reach.lean) | Finite one/all stages, agreement with `OpponentAttr`, total trap after removal, exclusion of a closed set, and extension through omitted edges. | `pg_attractor_through`, `pg_attractor`, `attract` |
| [`check_lower`, `short_below`, `short_step`, `short_compatible`, `stable_valid`, `completion_valid`, `completion_least`, `sandwich`, `short_exact`, `continue_exact`](PrefixFloors/AD/Completion.lean) | Lowering other labels preserves a passing test. A failed compatible coordinate advances to its next compatible rank. Fair lifts compute the least completion. Every intermediate seed between a seed and its completion has that same completion. | `regular_valid`, `mark_invalid_scalar`, `mark_invalid`, `ad_lift_tree_first_compatible`, `lift`, `run`, `ad_lift_continue_trace` |
| [`progress_pre`, `progress_cut`, `progress_wins`, `finite_dominion`, `other_dominion`](PrefixFloors/AD/Strategy.lean) | From compatibility and the local predicates, Lean derives a positional strategy and proves it wins the parity game throughout the finite region. | `ad_lift_verify` checks compatibility and the local regular and lazy predicates. `sym_solve_trace` reports the finite regions. |
| [`core_exclusion`, `core_set`](PrefixFloors/AD/Cut.lean) | Suppose an opposing strategy per start wins all plays staying in the set and permits first exits only at or beyond the side. Raising that subset of the core to the side preserves compatibility and completion. | `set_side` under the ambient exclusion hypothesis |
| [`Boundary.no_earlier`, `restrict_valid`, `Window.stay`, `incompatible`](PrefixFloors/AD/Strategy.lean) | No forced earlier visit, restricted validity below a side, and impossibility of overlapping opposing restricted cores on one common play. | `is_ad_scalar`, `is_ad_impl`, `sym_enter` |
| [`Band.trap`, `Band.restrict`, `Band.windowAt`, `Window.exclude_attr`, `Band.set`, `winning_set`, `Band.move`, `assign_first`, `move_destination`](PrefixFloors/AD/Updates.lean) | Boundaries survive both kinds of restriction. Successful tests, side updates and lazy moves preserve the global bounds. The next child or sibling assignment agrees with the first compatible rank. | `assign`, `move`, `set_side`, `sym_enter` |
| [`Ready.boundaries`, `lower_move`, `top_transfer`, `ambient_escape`, `repair`, `Descent.corrected_entry`](PrefixFloors/AD/Descent.lean) | For candidate U in the current remainder Gᵢ, remove B = Attr_P(Gᵢ ∖ U). The updated child core is Gᵢ ∖ B. Both bounds, both boundaries, totality and the P-trap hold. After swapping, the higher label may equal its side. | `sym_iteration`, `SYM_DESCEND` |
| [`separator_target`, `resume_safe`, `Return.compose`](PrefixFloors/AD/Return.lean) | The child's separator contains every vertex still strictly below the global child cut in Gᵢ. Attract it in Gᵢ, advance the unsupported Q side, set P's side on the attractor and pass the frontier to the next iteration. | `sym_return` |
| [`lower_return`, `higher_return`, `trace_safe`, `solve_safe`, `trace_exists`, `solve_exists`](PrefixFloors/AD/Trace.lean) | Induction over both entry shortcuts, empty domains, exhaustion, child recursion and the remaining siblings. Existence descends by level, remaining children and phase. | `sym_enter`, `sym_iteration`, `sym_return`, `solve` |
| [`initial_band`, `start_entry`, `symmetric_exists`, `symmetric_bounds`, `certify`, `symmetric_terminal`, `symmetric_exact`, `symmetric_rounds`](PrefixFloors/AD/Symmetric.lean) | Initialization, unsupported higher root tail, raw bounds, separator and exact certified outputs on the two fixed hosts. | `sym_solve_trace`, `ad_sym_solve_trace`, `run_symmetric` |
| [`lazy_closed`, `slice_core`, `exact_attractor`, `materialize_node`, `materialize`, `embedded_valid`, `covers_embedded`](PrefixFloors/AD/Export.lean) | Head plus tail is the full top attractor. Each child core is an opponent trap in the remainder, and core plus side is its full attractor. Empty cores have empty sides. Removals exhaust the domain. The converse covers encoded decompositions on opponent traps. | `materialize_top`, `materialize_tree`, `ad_lift_materialize`, `verify_top`, `verify_child_attractor`, `ad_result_verify_partial` |

### AD implementation boundary

The Lean trace specifies the successful fixed-host path in [ad_sym.c](../src/ad_sym.c) with the entry correction in [symmetric.md](../docs/symmetric.md). The root levels chosen by [ad_lift_solve.c](../src/ad_lift_solve.c) are adjacent even when shaving lowers the active maximum. The proof applies afresh to each such active game. It assumes the C owners, priorities, active edges and ordered ranks agree with the model, including the sorted child order and the tail and side ordinals in [ad_lift_tree.c](../src/ad_lift_tree.c). The scalar or packed tests must compute the stated one/all and through-safe predicates in the designated domain. The suspended frame must retain Gᵢ. The continuation in [ad_lift.c](../src/ad_lift.c) must test each round against one snapshot and lift exactly its failures.

The model uses pointwise maximum on the full transfer set. With the proved frontier, restricting the writes to the core has the same effect. `Decomposition` and `Forest` specify the ordered sets with empty blocks allowed. C must omit empty blocks, use a null tree for the empty region, copy the finite sets and take their complement for unresolved vertices. The proof checks the mathematical conditions in [ad_tree.c](../src/ad_tree.c). It does not verify C control flow, bitsets, SIMD, memory, integer limits, external IDs, host generators, the search or shaving policy, or Algorithm 8's growing implicit trees. No universality or complexity bound is assumed or proved. A successful verifier run is unnecessary as a Lean hypothesis.

### Small games and the root-level restriction

[`Regression.higher_side_entry`](PrefixFloors/AD/Regression.lean) instantiates the corrected entry on `0 1 0 0; 1 0 0 1,0;` from [test_ad_sym.c](../tests/test_ad_sym.c). Lean uses an Odd root at 1 and an Even root at 2 with one level-zero child. Both entry tests fail. Vertex 1 remains in the Even child at Odd TOP. Requiring strict membership in both cores would exclude this call.

**Counterexample for nonadjacent supplied roots.** The direct `ad_sym_solve` host checks accept the following game with an Odd root at 1 and an Even chain at levels 4, 2, 0. Both vertices are Even-owned.

```text
0 1 0 1;
1 0 0 1;
```

Even's ranks in order are H4, T4, H2, T2, H0, T0, S0, S2, TOP (0 through 8). Moving the unsupported higher tail puts both vertices at T2. Neither entry test passes. Odd attracts only vertex 0 to priority 1, so `sym_iteration` sets its Even label to S2. The Even child returns {1} and Even attracts both vertices. The raw Even ranks are **(7, 3)**. Cold lifting gives **(6, 4)**, so the debug assertion fails at vertex 0. In release builds continuation raises only vertex 1 to H0, giving **(7, 4)**. Even wins both.

**Completeness can fail.** Add `2 0 1 2,0;` and give Even's level-2 node two level-zero children. Odd now attracts {0, 2} to priority 1. On return Even attracts only {0, 1} because Odd can stay on the self-loop at 2. The Even side move sends vertex 2 to TOP. Cold Even ranks are **(6, 4, 7)**. The direct release call gives **(10, 4, 11)** after continuation and leaves vertex 2 unresolved, although Even wins it.

Winner soundness survives. On well-formed fixed hosts, continuation checks compatibility and runs until all local tests pass. Every reported finite region is therefore a dominion, even without leastness.

The CLI, installed ABI and Python all use adjacent roots. Direct calls check coverage and parity per host but omit the adjacency check needed for `top_transfer`. The C guard to reject supplied pairs unless `higher - lower == 1` is tracked separately.
