import PrefixFloors.Parity

namespace PrefixFloors
open Std

/-- View the same residual from the other player's pass. -/
def Game.swap (g : Game n) : Game n := { g with owned := fun v => !g.owned v }

private theorem play_swap (g : Game n) (p o : g.Strategy) (v : g.Vertex) (i : Nat) :
    g.swap.play o p v i = g.play p o v i := by
  induction i with
  | zero => rfl
  | succ i ih =>
    simp only [Game.play]
    rw [ih]
    simp only [Game.next, Game.swap]
    by_cases own : g.owned (g.play p o v i) <;> simp [own]

theorem dominion_opponent_wins (g : Game n) (odd : Bool) {region}
    (dom : Dominion g.swap (!odd) region) {v} (hv : region v) : OpponentWins g odd v := by
  obtain ⟨o, win⟩ := dom
  refine ⟨o, fun p => ?_⟩
  have h := (win v hv p).2
  change Wins g (!odd) (g.swap.play o p v) at h
  rwa [show g.swap.play o p v = g.play p o v from funext (play_swap g p o v)] at h

/-- Least closure of the target under the two queue-admission rules in
pg_attractor_through with safe = active. Moves range over residual edges. -/
inductive OpponentAttr (g : Game n) (target : g.Vertex → Prop) : g.Vertex → Prop
  | base {v} : target v → OpponentAttr g target v
  | opponent {v : g.Vertex} : g.owned v = false → (w : g.Move v) → OpponentAttr g target w.val →
      OpponentAttr g target v
  | player {v : g.Vertex} : g.owned v = true → (∀ w : g.Move v, OpponentAttr g target w.val) →
      OpponentAttr g target v

abbrev KnownWin (g : Game n) (odd : Bool) := OpponentAttr g (OpponentWins g odd)

/-- Accumulating a new dominion into previously known wins and attracting their
union preserves the seed invariant. The empty initial set satisfies it vacuously. -/
theorem accumulate_wins (g : Game n) (odd : Bool) {known region : g.Vertex → Prop}
    (prev : ∀ v, known v → KnownWin g odd v) (dom : Dominion g.swap (!odd) region)
    {v} (h : OpponentAttr g (fun w => known w ∨ region w) v) : KnownWin g odd v := by
  induction h with
  | base h => exact h.elim (prev _) (fun hr => .base (dominion_opponent_wins g odd dom hr))
  | opponent own w _ ih => exact .opponent own w ih
  | player own _ ih => exact .player own ih

theorem Strahler.known_win_top (g : Game n) (m e t : Nat) (odd : Bool) {v : g.Vertex}
    (known : KnownWin g odd v) : g.least (host m e t odd) v = top _ := by
  let H := host m e t odd
  let x := g.least H
  have valid : Valid (g.requirement H) x := mu_valid _ _
  induction known with
  | base win => exact (certified_iff_top g H _).mp (opponent_winning_certified g m e t odd win)
  | @opponent v own w _ ih =>
    apply le_antisymm
    · exact Nat.le_of_lt_succ (x v).isLt
    apply le_trans _ (valid _)
    simp only [Game.requirement, v.property, ite_true, own]
    have bound := le_maximum (f := fun z => H.step (g.priority v) (x z)) w.property
    change x w.val = top _ at ih
    rwa [ih, H.step_top] at bound
  | @player v own _ ih =>
    apply le_antisymm
    · exact Nat.le_of_lt_succ (x v).isLt
    apply le_trans _ (valid _)
    simp only [Game.requirement, v.property, ite_true, own]
    apply le_minimum
    intro w hw
    have eq : x w = top _ := ih ⟨⟨w, (List.mem_filter.mp hw).2⟩, hw⟩
    rw [eq, H.step_top]
    exact le_refl _

/-- The nonincremental solver may change hosts between the two passes. Only
the residual and its priorities are shared. -/
theorem Strahler.previous_pass_attr_top (g : Game n) (odd : Bool) (oldM oldE oldT m e t : Nat)
    {previous : State n (leaves oldM oldE oldT).length}
    (valid : Valid (g.swap.requirement (host oldM oldE oldT (!odd))) previous)
    {known : g.Vertex → Prop} (prev : ∀ w, known w → KnownWin g odd w) {v : g.Vertex}
    (attr : OpponentAttr g (fun w => known w ∨ (previous w).val < (leaves oldM oldE oldT).length) v) :
    g.least (host m e t odd) v = top _ :=
  known_win_top g m e t odd (accumulate_wins g odd prev
    (finite_dominion g.swap oldM oldE oldT (!odd) valid) attr)

/-- Exactness with seeds supplied by the dominion/attractor invariant. -/
theorem Strahler.known_wins_worklist_exact (g : Game n) (m e t : Nat) (odd : Bool)
    (known : Fin n → Bool) (seeds : ∀ v, known v → ∃ ha, KnownWin g odd ⟨v, ha⟩)
    (xs : Nat → State n (leaves m e t).length) (seed : xs 0 = passSeed g m e t odd known)
    (steps : ∀ i, LiftStep (g.requirement (host m e t odd)) (xs i) (xs (i+1)))
    (coverage : WorklistCoverage g (host m e t odd) xs) :
    ∃ T, ∀ u ≥ T, xs u = g.least (host m e t odd) := by
  apply prefix_floors_worklist_exact g m e t odd known _ xs seed steps coverage
  intro v hv
  obtain ⟨_, win⟩ := seeds v hv
  exact (certified_iff_top g _ v).mpr (known_win_top g m e t odd win)

/-- Removing the opponent's attractor retains all moves at opponent vertices
and at least one move at P vertices. -/
private theorem surviving_move (g : Game n) {target} {v : g.Vertex}
    (outside : ¬ OpponentAttr g target v) : ∃ w : g.Move v, ¬ OpponentAttr g target w.val := by
  apply Classical.byContradiction
  intro none
  have allIn (w : g.Move v) : OpponentAttr g target w.val :=
    Classical.byContradiction (fun h => none ⟨w, h⟩)
  cases own : g.owned v with
  | true => exact outside (.player own allIn)
  | false =>
    obtain ⟨w, hw, ha⟩ := g.total v v.property
    let move : g.Move v := ⟨⟨w, ha⟩, List.mem_filter.mpr ⟨hw, ha⟩⟩
    exact outside (.opponent own move (allIn move))

noncomputable def Game.shave (g : Game n) (target : g.Vertex → Prop) : Game n := by
  classical
  let survives := fun v => ∃ ha, ¬ OpponentAttr g target ⟨v, ha⟩
  refine { g with active := fun v => decide (survives v), total := ?_ }
  intro v hv
  obtain ⟨ha, outside⟩ := of_decide_eq_true hv
  obtain ⟨w, hw⟩ := surviving_move g outside
  exact ⟨w.val, (List.mem_filter.mp w.property).1, decide_eq_true ⟨w.val.property, hw⟩⟩

theorem shave_active (g : Game n) (target : g.Vertex → Prop) (v : Fin n) :
    (g.shave target).active v ↔ ∃ ha, ¬ OpponentAttr g target ⟨v, ha⟩ := by
  classical
  exact decide_eq_true_iff

/-- Extend the new least measure by TOP off the surviving game. It satisfies
the old constraints, so old μ is at most new μ on every surviving vertex. -/
theorem least_le_after_shave (g : Game n) (H : Host l) (target : g.Vertex → Prop) :
    ∀ v, (g.shave target).active v → g.least H v ≤ (g.shave target).least H v := by
  let s := g.shave target
  let x := s.least H
  let ext := fun w => if s.active w then x w else top l
  have valid : Valid (s.requirement H) x := mu_valid _ _
  have oldValid : Valid (g.requirement H) ext := by
    intro v
    by_cases hv : s.active v
    · obtain ⟨ha, outside⟩ := (shave_active g target v).mp hv
      change g.requirement H ext v ≤ (if s.active v then x v else top l)
      rw [ite_eq_left hv]
      apply le_trans _ (valid v)
      have owner : s.owned v = g.owned v := rfl
      simp only [Game.requirement, ha, hv, ite_true, owner]
      cases own : g.owned v with
      | false =>
        apply maximum_le
        intro w hw
        obtain ⟨edge, active⟩ := List.mem_filter.mp hw
        let move : g.Move ⟨v, ha⟩ := ⟨⟨w, active⟩, hw⟩
        have keep : s.active w := (shave_active g target w).mpr
          ⟨active, fun inside => outside (.opponent own move inside)⟩
        simp only [ext, keep, ite_true]
        exact le_maximum (f := fun z => H.step (g.priority v) (x z))
          (List.mem_filter.mpr ⟨edge, keep⟩)
      | true =>
        apply le_minimum
        intro w hw
        obtain ⟨edge, keep⟩ := List.mem_filter.mp hw
        obtain ⟨active, _⟩ := (shave_active g target w).mp keep
        have oldEdge : w ∈ g.succ v := List.mem_filter.mpr ⟨edge, active⟩
        change _ ≤ H.step (g.priority v) (x w)
        simpa only [ext, ite_eq_left keep] using
          minimum_le (f := fun z => H.step (g.priority v) (ext z)) oldEdge
    · simp only [ext, ite_eq_right hv]
      exact Nat.le_of_lt_succ (g.requirement H ext v).isLt
  intro v hv
  change s.active v = true at hv
  simpa only [ext, ite_eq_left hv] using mu_least _ (g.requirement_mono H) oldValid v

theorem known_empty_after_shave (g : Game n) (H : Host l) (target : g.Vertex → Prop)
    (empty : ∀ v, g.active v → g.least H v = top l) :
    ∀ v, (g.shave target).active v → (g.shave target).least H v = top l := by
  intro v hv
  obtain ⟨ha, _⟩ := (shave_active g target v).mp hv
  have bound := least_le_after_shave g H target v hv
  rw [empty v ha] at bound
  exact le_antisymm (Nat.le_of_lt_succ ((g.shave target).least H v).isLt) bound

end PrefixFloors
