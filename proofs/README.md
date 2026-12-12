# Soundness of bounded prefix floors

For either player and every effective Strahler host, the two-step floor and TOP seeds from earlier opponent dominions and attractors reach the cold least labelling μ of the current total residual game. `Strahler.known_wins_worklist_exact` derives the seed bound and gives exactness for a sweep followed by predecessor notifications. `known_empty_after_shave` justifies reusing an empty pass after opponent attractor removal on the same host. Both names are relative to `PrefixFloors`. [Attractor.lean](PrefixFloors/Attractor.lean)

## Check

From the repository root on the shared machine, run

```sh
~/.local/bin/capped -m 2G -t 64 proofs/check.sh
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
