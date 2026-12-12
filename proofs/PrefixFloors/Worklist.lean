import PrefixFloors.Game

namespace PrefixFloors
open Std

/-- At a maximum vertex an incoming notification can check just the notifying edge. -/
def edgeRequirement (g : Game n) (H : Host l) (x : State n l) (v w : Fin n) :=
  if g.owned v then g.requirement H x v else H.step (g.priority v) (x w)

theorem edge_le_requirement (g : Game n) (H : Host l) (x : State n l) {v w}
    (active : g.active v) (edge : w ∈ g.succ v) :
    edgeRequirement g H x v w ≤ g.requirement H x v := by
  unfold edgeRequirement
  cases own : g.owned v
  · simp only [Game.requirement, active, own, ite_true, Bool.false_eq_true, ite_false]
    exact le_maximum (f := fun z => H.step (g.priority v) (x z)) edge
  · exact le_refl _

private theorem maximum_le {f : α → Label l} {a : Label l} {ws : List α}
    (h : ∀ w ∈ ws, f w ≤ a) : extremum false f ws ≤ a := by
  induction ws with
  | nil => exact Nat.zero_le _
  | cons w ws ih =>
    exact max_le_iff.mpr ⟨h w (by simp), ih (fun z hz => h z (by simp [hz]))⟩

private theorem valid_of_edges (g : Game n) (H : Host l) (x : State n l)
    (h : ∀ v, g.active v → ∀ w ∈ g.succ v, edgeRequirement g H x v w ≤ x v) :
    Valid (g.requirement H) x := by
  intro v
  cases active : g.active v with
  | false => simp [Game.requirement, active]
  | true =>
    cases own : g.owned v with
    | true =>
      obtain ⟨w, hw, ha⟩ := g.total v active
      simpa only [edgeRequirement, own, ite_true] using h v active w (List.mem_filter.mpr ⟨hw, ha⟩)
    | false =>
      simp only [Game.requirement, active, ite_true, own]
      apply maximum_le
      exact fun w hw => by simpa [edgeRequirement, own] using h v active w hw

/-- Compares the actual requests made by a sweep/worklist with the full lift.
The lower bound allows idle attempts. The upper bound allows a single-edge
maximum update by edge_le_requirement. -/
def LiftStep (R : State n l → State n l) (x y : State n l) :=
  Below x y ∧ Below y (lift R (fun _ => true) x)

/-- A full sweep checks each edge constraint. After an increase, notification
of the affected predecessors rechecks every edge constraint whose value rose. -/
structure WorklistCoverage (g : Game n) (H : Host l) (xs : Nat → State n l) : Prop where
  sweep : ∀ v, g.active v → ∀ w ∈ g.succ v, ∃ u,
    edgeRequirement g H (xs u) v w ≤ xs (u+1) v
  notify : ∀ v, g.active v → ∀ w ∈ g.succ v, ∀ t,
    edgeRequirement g H (xs t) v w < edgeRequirement g H (xs (t+1)) v w →
    ∃ u ≥ t+1, edgeRequirement g H (xs u) v w ≤ xs (u+1) v

theorem worklist_exact (g : Game n) (H : Host l) (xs : Nat → State n l)
    (seed : Below (xs 0) (g.least H)) (steps : ∀ t, LiftStep (g.requirement H) (xs t) (xs (t+1)))
    (coverage : WorklistCoverage g H xs) :
    ∃ T, ∀ u ≥ T, xs u = g.least H := by
  have inc (t u) (le : t ≤ u) : Below (xs t) (xs u) := by
    induction le with
    | refl => exact fun _ => le_refl _
    | step h ih => exact fun v => le_trans (ih v) ((steps _).1 v)
  have bounded (t) : Below (xs t) (g.least H) := by
    induction t with
    | zero => exact seed
    | succ t ih =>
      exact fun v => le_trans ((steps t).2 v) (max_le_iff.mpr
        ⟨ih v, le_trans (g.requirement_mono H ih v) (mu_valid _ (g.requirement_mono H) v)⟩)
  obtain ⟨T, eq⟩ := eventually_constant xs inc
  have upper (u v) : xs u v ≤ xs T v := by
    by_cases h : u ≤ T
    · exact inc u T h v
    · rw [eq u (by omega)]; exact le_refl _
  have valid : Valid (g.requirement H) (xs T) := by
    apply valid_of_edges
    intro v active w edge
    let need := fun t => edgeRequirement g H (xs t) v w
    have mono {t u} (h : t ≤ u) : need t ≤ need u := by
      unfold need edgeRequirement
      split
      · exact g.requirement_mono H (inc t u h) v
      · exact H.mono _ (inc t u h w)
    have met (t) : need t ≤ xs T v := by
      induction t with
      | zero =>
        obtain ⟨u, checked⟩ := coverage.sweep v active w edge
        exact le_trans (mono (Nat.zero_le u)) (le_trans checked (upper _ v))
      | succ t ih =>
        by_cases rises : need t < need (t+1)
        · obtain ⟨u, hu, checked⟩ := coverage.notify v active w edge t rises
          exact le_trans (mono hu) (le_trans checked (upper _ v))
        · exact le_trans (not_lt.mp rises) ih
    exact met T
  have least := mu_least _ (g.requirement_mono H) valid
  exact ⟨T, fun u hu => (eq u hu).trans (funext fun v => le_antisymm (bounded T v) (least v))⟩

/-- A worklist that consumes pending work on idle steps reaches its return
condition at the exact answer. Pending work includes the initial sweep. -/
theorem worklist_drains {xs : Nat → State n l} {answer : State n l}
    (exactness : ∃ T, ∀ u ≥ T, xs u = answer) (pending : Nat → Nat)
    (consume : ∀ u, xs (u+1) = xs u → 0 < pending u → pending (u+1) < pending u) :
    ∃ t, pending t = 0 ∧ xs t = answer := by
  obtain ⟨T, eq⟩ := exactness
  suffices drains : ∃ t ≥ T, pending t = 0 by
    obtain ⟨t, ht, empty⟩ := drains
    exact ⟨t, empty, eq t ht⟩
  apply Classical.byContradiction
  intro never
  have countdown (k) : pending (T+k) + k ≤ pending T := by
    induction k with
    | zero => exact Nat.le_refl _
    | succ k ih =>
      have nonempty : 0 < pending (T+k) := Nat.pos_of_ne_zero (fun z => never ⟨T+k, by omega, z⟩)
      have := consume (T+k) ((eq _ (by omega)).trans (eq _ (by omega)).symm) nonempty
      change pending ((T+k)+1) + (k+1) ≤ pending T
      omega
  have := countdown (pending T + 1)
  omega

end PrefixFloors
