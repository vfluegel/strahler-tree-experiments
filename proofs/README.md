# Soundness of bounded prefix floors

For either player and every effective Strahler host, installing the two-step floor together with certified TOP seeds gives exactly the cold least labelling on the current total residual game. The entry points are `Strahler.prefix_floors_exact` for fair vertex lifts and `Strahler.prefix_floors_worklist_exact` for a sweep followed by predecessor notifications. Both are in the `PrefixFloors` namespace. The host requirements H1 and H2 are theorems for all legal parameters. [Host.lean](PrefixFloors/Host.lean)

## Check

From the repository root on the shared machine, run

```sh
~/.local/bin/capped -m 2G -t 64 proofs/check.sh
```

On a CI runner with elan, run `proofs/check.sh`. The project pins Lean 4.35.0, has no external package dependencies, and treats warnings as errors. The script builds serially and audits the transitive axiom dependencies of every library declaration, including private and generated declarations. It prints the dependencies it found and accepts only `propext`, `Classical.choice`, and `Quot.sound`. [check.sh](check.sh) · [AuditAxioms.lean](AuditAxioms.lean)

## Model and implementation boundary

- A pass fixes the player P. `Game.owned v` means that P owns v. Each active vertex has an active successor. All extrema and edge checks filter by the active set. The mathematical state extends the residual labelling by bottom outside that set. Comparisons with C concern the active coordinates.
- A finite chain with ℓ leaves uses ranks `Fin (ℓ + 1)`. The first leaf has rank 0 and TOP has rank ℓ. For U(k,t,h), the generator takes `m = k−1`, `e = h−k` and budget `t`. Thus `depth = m+e = h−1`. Every choice of these natural numbers is a legal effective host, including depth zero. The U/V recurrence enumerates the words read by the oracle. Bits 0 and 1 are encoded by symbols 0 and 2, with symbol 1 ending each component. Lexicographic comparison then implements `0 < end < 1`. [Canonical host description](../docs/host-monotonicity.md) · [stree.c](../src/stree.c) · [Oracle](../tests/test_bounded_strpm.py)
- The certificate premise at v excludes a valid labelling of the **current** pass that is finite at v. Other vertices may carry TOP. The caller supplies this premise for its earlier opponent dominions and attractors. Deriving it from parity-game winning strategies and proving the C attractor implementation correct are outside this development.
- The worklist theorem uses two properties of a trace. Each attempt is inflationary and bounded by a full lift. The initial sweep checks every active constraint, and a constraint whose requirement rises receives a subsequent check. At an opponent vertex, each outgoing edge contributes a separate constraint. The return theorem counts pending work through the end of the sweep and queue. These are specifications for the scalar and SIMD loops. Lean verifies the rank model and compact floor edit. C control flow, memory operations, packing, and the computation of earlier certificates remain implementation boundaries.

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
| `certified_iff_top`, `seed_max_below`, `combined_seed_below` | “A vertex certified for the opponent.” Excluding every valid measure finite at v is equivalent to μ(v)=TOP. Taking the maximum of the two seeds preserves the bound. | `pm_solve` supplies known wins, `pm_lift_pass` installs TOP, `apply_prefix_floors` skips those slots |
| `run_increases`, `coordinate_stable`, `eventually_constant`, `fair_run_valid` | “At termination all constraints hold.” Each coordinate increases only finitely often. Weak fairness services every continuously enabled vertex, so the stable state is valid. | Full lifts in `lift_vertex` and `strpm_simd_lift` |
| `run_bounded`, `fair_seed_exact`, `prefix_floors_exact` | “Each ordinary lift.” Any fair order reaches μ in finitely many steps from a seed below μ. The concrete instance installs the combined seed for the pass. | `pm_lift_pass`; reinstantiate after removal in `pm_solve` |
| `edge_le_requirement`, `maximum_le`, `valid_of_edges`, `worklist_exact`, `prefix_floors_worklist_exact`, `worklist_drains` | “The first full sweep” and “The predecessor worklist.” A maximum update may inspect just the notifying edge. Sweep and notification coverage give terminal validity, and finite pending work drains after the last increase. | Targeted updates in `lift_vertex` and `strpm_simd_lift`, sweep and dirty stack in `pm_lift_pass` |

The exactness results quantify over the pass's game, priority map, and host. Applying them after a shave requires totality and certificates for the newly induced residual. The known-empty shortcut uses the same TOP criterion at every active vertex. [Game.lean](PrefixFloors/Game.lean) · [Floors.lean](PrefixFloors/Floors.lean) · [Worklist.lean](PrefixFloors/Worklist.lean) · [Leaves.lean](PrefixFloors/Leaves.lean)

### Cumulative prefix count (b)

`three_leaves`, `cycle_iff`, `least_labels`, and `cumulative_exceeds_least` verify the paragraph beginning “Take three vertices.” Only vertex 0 lies on a cycle. The cold ranks at vertices 0, 1, 2 are 0, 1, 0. Counting on the unique play from 2 and applying both caps selects rank 1, strictly above μ(2). The instance uses kernel `decide` and the same host, transition, and least-labelling definitions as the general theorem. The dropped proposal has no C function. [Counterexample.lean](PrefixFloors/Counterexample.lean)
