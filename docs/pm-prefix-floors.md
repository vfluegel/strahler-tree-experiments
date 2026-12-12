# Bounded prefix floors for Strahler PM

`pg2pmdot --algorithm=strahler --prefix-floors` uses two local steps at the
start of each player pass. Both scalar and packed lifts start from the same
host labels. The default `skip-chain-tab` search enables these floors. Pass
`--no-prefix-floors` to disable local prefix floors. Full-game passes can
still seed known opponent wins at TOP.

## Order and progress in one pass

Fix the certified player P, the current total residual game A and the pass's
effective host U(k,t,d+1), with k clipped to d+1. Finite labels are its leaves
in left-to-right order, followed by TOP. In the compact encoding, compare
components from the root, and strings at their first differing symbol with
`0 < end < 1`. Level 0 is the root component. For a priority q the last
retained level j is d−1−floor(q/2) for Even and d−1−ceil(q/2) for Odd.
The cutoff −1 retains the empty prefix. TOP exceeds every finite prefix,
including the empty one.

Write T(q,x) for the first leaf whose j-prefix is at least that of x, or
strictly greater when q has the opposite parity to P. A missing leaf gives
TOP, and T(q,TOP) = TOP. Prefix blocks are intervals in the leaf order, so
both transitions are monotone. At a P-owned vertex the progress requirement
is the minimum of T over its active successors, and at an opponent vertex it
is the maximum. The cold least labelling μ satisfies all these requirements.

## Local floor (a)

Let b be the first leaf and s the next leaf, with s = TOP on a chain. A
strict step from any finite successor must cross at least one leaf boundary,
so it requires at least s. For a nonstrict step we need to know whether s
survives truncation.

If k=1 or t=0 the host has a single leaf. Otherwise b has t+1 zeros in
component 0 and a single zero in each of components 1 through k−2. All
later components are empty. Its first component has exhausted the budget of
t non-leading bits, forcing this unique suffix under the canonical Strahler
constraints. The next root string is the parent string of t zeros in
bitstring order. At k=2 the remaining components are empty. At k>2 its
least legal completion spends the freed bit at level 1, giving two zeros
there and one at each level 2 through k−2. This gives s, the first leaf in
the second root block. In PMMeasure storage the change from b is just a
length decrement (k=2) or moving the zero at offset t to level 1 (k>2).
On a chain only the TOP marker changes. This also covers the dummy bottom
string used by the k=1 implementation. See [the canonical host description](host-monotonicity.md).

Start with all vertices at b. In the first step mark each vertex of strict
priority. In the second step keep those marks. At a nonstrict vertex mark
it if both of the following hold.

- The cutoff includes level 0, or s is TOP.
- Every active successor was marked in step one for a P-owned vertex, or
  some active successor was marked for an opponent-owned vertex.

The local floor is s at marked vertices and b elsewhere. The first-step
claim follows from strict progress. For the second, a marked successor has
μ ≥ s. With a nonempty cutoff, T(q,s) = s because b and s differ already
at level 0 and s starts its root block. On a chain T(q,s) = TOP even at
the empty cutoff. Monotonicity and the specified minimum or maximum give
μ(v) ≥ s. The remaining vertices have the trivial bound b ≤ μ(v).

Step one is a parity test that can be read directly at each successor during
step two. The implementation therefore scans each vertex and at most its
outgoing edges once. Installing a floor changes one field regardless of k,
t or depth. The additional cost is O(n+m) time for B=2 and O(1) scratch,
where n and m count the stored graph, including edges tested for membership
in A. The sweeps perform no full-measure comparisons or successor operations.

## Exactness across seeds and shaves

A vertex certified for the opponent by an earlier dominion and attractor
in the same residual game has μ = TOP on every current Strahler host.
In any valid labelling, P can choose a successor attaining the minimum.
From a finite label that choice and every opponent move preserve finiteness.
Against a positional opponent the play repeats a cycle. At the cutoff of
its highest priority, the label prefixes never increase around the cycle.
If that priority had the opponent's parity, its edge would strictly decrease
the prefix, contradicting the return to the same vertex. Thus the finite
region of an earlier valid opponent pass is an opponent dominion. In the
current pass every vertex of that dominion must have label TOP. The
attractor preserves TOP because an opponent-owned vertex needs just one TOP
successor and a P-owned vertex needs all active successors to be TOP.

Taking the pointwise maximum of the TOP seed and the local floor stays
below μ. Each lift is inflationary and bounded by a full lift, so induction
keeps every label at most μ. The initial sweep checks every active
constraint, and predecessor notifications recheck constraints whose
requirements rise. At termination all constraints hold, so leastness also
gives μ ≤ the terminal labelling.

After preprocessing or any iterative shave, each pass uses its newly
induced total game. This includes Odd's pass immediately after Even's
removal. For the
known-empty shortcut, the previous pass for P must have found no finite
labels on the same host and priority map, with only opponent attractors
removed since. Every surviving opponent vertex keeps all its active moves,
and every surviving P vertex keeps at least one. Extending the new least
labelling by TOP on removed vertices satisfies the old constraints. Thus
old μ ≤ new μ on survivors, and the previous all-TOP answer remains exact
after any number of such shaves. Empty, skipped and fully TOP-seeded passes
need no floor scan.

Lean checks these seed and shortcut arguments, the two local host facts,
worklist exactness under the stated sweep and notification rules, and the
cumulative-count counterexample below. Applying the results to C assumes
the passes implement the model, including the attractor and seed sets, the
shortcut guard, and the scalar or SIMD worklist trace. The theorem-to-C
mapping and build instructions are in the [Lean proof guide](../proofs/README.md).

## Cumulative prefix count (b)

For each strict priority p, stop a play on entry to the first vertex lying
on any directed cycle in A. Count the earlier vertices with strict priority
q ≥ p, and take the minimum over plays from v. Every play reaches a cyclic
vertex within n steps. Let c be this minimum capped at both the leaf budget
2^t and the number of distinct finite p-prefixes minus one. Number those
prefixes from zero in host order. The proposed floor is the maximum over p
of the first leaf in prefix block c, with b as the default. Even counting
only the first B=2 vertices before the stopping point can exceed μ.

Take three vertices with priorities 2, 1, 0, one edge from 2 to 1, one
from 1 to 0, and a loop at 0. Owners are immaterial. For Even in the
depth-one host k=2, t=1, the three leaves have root strings 00, 0, 01.
At priority 0 the cold label is 00, and priority 1 requires 0. Priority 2
has cutoff −1, so its least legal response is 00. Every play from that
vertex encounters one priority-1 step before the cycle, but assigning it
the second 1-prefix would assign `0` above `00`. Capping the count still retains
one. Swapping the players and adding one to every priority gives the same
reset for Odd. We drop (b).

## Observing a pass

With the flag, each player line in `--stats` and each emitted player object
in `--format=json` includes `floored_vertices` and `floor_seconds`. The count
records active vertices raised above their existing seed. Time is monotonic
wall time spent scanning and installing floors, before SIMD packing and
ordinary lifts. An omitted scan costs zero. The normal lift and attempt
counters start after seeding.

Add `--trace=FILE` for JSON Lines following the `strahler-trace/1` header
and step numbering. Each completed host round emits a `prefix_floors` phase
per player with the round number, `scheduled_pair`, player `depth`, effective
`round_pair`, active count and the two floor measurements. The first Even
phase lists the vertex IDs still active after preprocessing in `initial_active`.
Each phase lists the vertices with `non_top` measures and the additional
`attracted` vertices. Replay removes both sets from the residual. Each
full-game round starts from the initial set, while iterative rounds carry
the residual forward between passes.

Replay uses the header options, initial active count and player depths to
derive the host order. It checks each scheduled pair and each player's
effective `k` capped at `depth + 1`. The terminal round count must match
the number of Even/Odd pairs. Completion requires an empty residual, and a
partial result requires an exhausted schedule that permits a partial run.
Replay needs the vertex IDs to verify completion in saved PM traces.

The heat-map journal sums both players' `floored_vertices` and `floor_seconds`.
Its `floor_stats_scope` field identifies which rounds contributed.

| Backend | Scope | Rounds included by `--format=stats` |
| --- | --- | --- |
| `pm-strahler-floors` | `terminal_round` | The selected full-game round only |
| `pm-strahler-skip-chain-tab-floors+iter` | `all_rounds` | Every round, including repeated hosts |

On interrupted runs the totals include only complete player lines written
before interruption. A vertex can contribute in more than one pass. Readers
infer the scope from the backend for older journals that omit the field.

## Measurements

Both runs used `--algorithm=strahler --iter-shave --search=skip-chain-tab
--format=json --stats`, default backend selection, and verification. The flag-off
binary was built from 9757a05. Both binaries used GCC 15.3.1, Meson's
debugoptimized preset and assertions. Times below are sums from one run.
A player pass counts even when the residual is empty or the known-empty
shortcut answers it. The parenthesized count includes only passes with
at least one lift attempt. The host sequence and both pass counts agreed
between runs on every game.

| Game | Rounds | Player passes (with attempts) | Lifts off | Lifts on | Vertices floored across passes | Floor seconds off / on |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| cabp_swp.ehoa.pg | 15 | 30 (17) | 20,462,576 | 11,944,713 | 8,411,561 | 0 / 0.104159 |
| n5.pg | 13 | 26 (25) | 146,558,363 | 150,259,645 | 445,356 | 0 / 0.011228 |
| n6.pg | 17 | 34 (33) | 2,588,888,115 | 2,597,883,532 | 2,050,819 | 0 / 0.075267 |

CABP saved 8,517,863 lifts. Nester-5 used 3,701,282 more and Nester-6
used 8,995,417 more. Seeding changes the jumps and the order in which the
worklist reaches predecessors. The comparison measures lift counts and
floor overhead. Each run reached a verified complete solution.

## Exactness checks

The C differential enumerates all 576 total labelled two-vertex games
with priorities 0 through 3. It compares every active label against
`pm_lift` from bottom, for both players on four hosts, including the TOP
marker and every level and bit of a finite label. Meson runs it with the
scalar and SIMD backend selections. The fixture tests also compare with an
independent synchronous solver over generated leaves, and compare the
complete round certificates before and after enabling floors during
iterative shaving, with and without initial shaving and compression. These
include the nine-vertex `tests/games/shave_wcwc.pg`. At (2,1) on
`tests/games/pm_cycle.pg`, Even's single strict vertex starts at its final
label. The two-player run goes from one lift to zero.

The full JSON certificates matched 9757a05 in all 45 benchmark rounds
across the three inputs. A separate fixed-host
comparison at (3,1) also matched on every game in `examples/` and both
Nester inputs. With the flag off, 384 comparisons across
`tests/games/` matched exit status, stderr and output bytes in stats,
DOT, leaves and JSON. For JSON the comparison excluded the build's version
string, which identifies the worktree.
