import PrefixFloors.Game

namespace PrefixFloors
open Std

/-- On every nonempty host this is rank 1, possibly TOP. -/
def second (l : Nat) : Label l := ⟨min 1 l, by omega⟩

structure FloorFacts (H : Host l) (strict : Nat → Bool) (kept : Nat → Nat) : Prop where
  strict_step : ∀ q, strict q → ∀ x, x ≠ top l → second l ≤ H.step q x
  survives : ∀ q, strict q = false → (0 < kept q ∨ second l = top l) →
    second l ≤ H.step q (second l)

variable (g : Game n) (H : Host l) (strict : Nat → Bool) (kept : Nat → Nat)

def inherits (v : Fin n) : Bool :=
  if g.owned v then (g.succ v).all (fun w => strict (g.priority w))
  else (g.succ v).any (fun w => strict (g.priority w))

def localFloor (v : Fin n) : Label l :=
  if g.active v && (strict (g.priority v) ||
      ((0 < kept (g.priority v) || second l == top l) && inherits g strict v))
  then second l else 0

private theorem strict_bound (facts : FloorFacts H strict kept) {x : State n l}
    (valid : Valid (g.requirement H) x) {v} (active : g.active v) (hs : strict (g.priority v)) :
    second l ≤ x v := by
  have every (w : Fin n) : second l ≤ H.step (g.priority v) (x w) := by
    by_cases h : x w = top l
    · rw [h, H.step_top]
      exact Nat.le_of_lt_succ (second l).isLt
    · exact facts.strict_step _ hs _ h
  apply le_trans _ (valid v)
  simp only [Game.requirement, active, ite_true]
  cases g.owned v
  · obtain ⟨w, hw, ha⟩ := g.total v active
    exact le_trans (every w) (le_maximum (f := fun w => H.step (g.priority v) (x w)) (List.mem_filter.mpr ⟨hw, ha⟩))
  · exact le_minimum (fun w _ => every w)

theorem local_floor_below (facts : FloorFacts H strict kept) {x : State n l}
    (valid : Valid (g.requirement H) x) : Below (localFloor g strict kept) x := by
  intro v
  unfold localFloor
  split
  next mark =>
    simp only [Bool.and_eq_true, Bool.or_eq_true, decide_eq_true_eq, beq_iff_eq] at mark
    obtain ⟨active, hs | ⟨cut, inherited⟩⟩ := mark
    · exact strict_bound g H strict kept facts valid active hs
    by_cases hs : strict (g.priority v)
    · exact strict_bound g H strict kept facts valid active hs
    have progress (w) (hm : w ∈ g.succ v) (hw : strict (g.priority w)) :
        second l ≤ H.step (g.priority v) (x w) := by
      exact le_trans (facts.survives _ (by simpa using hs) cut)
        (H.mono _ (strict_bound g H strict kept facts valid (List.mem_filter.mp hm).2 hw))
    apply le_trans _ (valid v)
    simp only [Game.requirement, active, ite_true]
    cases own : g.owned v with
    | false =>
      obtain ⟨w, hw, hs⟩ := List.any_eq_true.mp (by simpa [inherits, own] using inherited :
        (g.succ v).any (fun w => strict (g.priority w)) = true)
      exact le_trans (progress w hw hs) (le_maximum (f := fun w => H.step (g.priority v) (x w)) hw)
    | true =>
      apply le_minimum
      exact fun w hw => progress w hw ((List.all_eq_true.mp
        (by simpa only [inherits, own, ite_true] using inherited)) w hw)
  next => exact Nat.zero_le _

/-- A certificate may use TOP elsewhere. Only the label at v must be finite. -/
def Certified (v : Fin n) := ¬ ∃ x, Valid (g.requirement H) x ∧ x v ≠ top l

theorem certified_iff_top (v : Fin n) : Certified g H v ↔ g.least H v = top l := by
  constructor
  · intro cert
    exact Classical.byContradiction fun h => cert ⟨_, mu_valid _ _, h⟩
  · rintro eq ⟨x, valid, finite⟩
    have h := mu_least _ (g.requirement_mono H) valid v
    change g.least H v ≤ x v at h
    rw [eq] at h
    exact finite (le_antisymm (Nat.le_of_lt_succ (x v).isLt) h)

def topSeed (known : Fin n → Bool) (v : Fin n) : Label l := if known v then top l else 0

theorem combined_seed_below (facts : FloorFacts H strict kept) {known : Fin n → Bool}
    (cert : ∀ v, known v → Certified g H v) :
    Below (fun v => max (topSeed known v) (localFloor g strict kept v)) (g.least H) := by
  apply seed_max_below _ (local_floor_below g H strict kept facts (mu_valid _ _))
  intro v
  unfold topSeed
  split
  next h => change top l ≤ g.least H v; rw [(certified_iff_top g H v).mp (cert v h)]; exact le_refl _
  next => exact Nat.zero_le _

end PrefixFloors
