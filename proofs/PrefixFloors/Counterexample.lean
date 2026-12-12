import PrefixFloors.Host

namespace PrefixFloors.Counterexample
open Strahler

def next (v : Fin 3) : Fin 3 := ⟨v.val - 1, by omega⟩

def game : Game 3 where
  active _ := true
  edges v := [next v]
  total v _ := ⟨next v, by simp, rfl⟩
  owned _ := true
  priority v := v.val

abbrev H := host 1 0 1 false

theorem three_leaves : leaves 1 0 1 = [[0,0,1], [0,1], [0,2,1]] := by decide

def coldAnswer (v : Fin 3) : Label (leaves 1 0 1).length := if v = 1 then 1 else 0

theorem least_labels : game.least H = coldAnswer := by
  let R := game.requirement H
  have valid : ∀ v, R coldAnswer v ≤ coldAnswer v := by decide
  have upper := mu_least R (game.requirement_mono H) valid
  have oneSweep : ∀ v, coldAnswer v ≤ run R (fun _ => 0) (fun _ _ => true) 1 v := by decide
  have lower := run_bounded R (seed := fun _ => 0) (game.requirement_mono H) (fun _ => Nat.zero_le _)
    (mu_valid R (game.requirement_mono H)) (fun _ _ => true) 1
  exact funext fun v => Std.le_antisymm (upper v) (Std.le_trans (oneSweep v) (lower v))

/-- The game has one play per start. A positive return time characterizes a cycle. -/
def walk (v : Fin 3) : Nat → Fin 3
  | 0 => v
  | t+1 => next (walk v t)

theorem cycle_iff (v : Fin 3) : (∃ t, walk v (t+1) = v) ↔ v = 0 := by
  have rank (t) : (walk v t).val = v.val - t := by
    induction t with
    | zero => rfl
    | succ t ih => change (walk v t).val - 1 = _; rw [ih]; omega
  constructor
  · rintro ⟨t, ret⟩
    have := rank (t+1)
    rw [ret] at this
    apply Fin.ext
    change v.val = 0
    omega
  · rintro rfl
    exact ⟨0, rfl⟩

/-- Count the strict q ≥ 1 on the unique play before the first cyclic vertex. -/
def countBeforeLoop : Nat → Fin 3 → Nat
  | 0, _ => 0
  | fuel+1, v =>
    if v = 0 then 0 else
      (if strictAt false (game.priority v) && game.priority v ≥ 1 then 1 else 0) +
      countBeforeLoop fuel (next v)

/-- Priority 1 is the only strict priority in this game. -/
def proposedFloor : Nat :=
  let xs := leaves 1 0 1
  let key := cut (retained false 1 1)
  let blocks := (xs.map key).eraseDups
  let c := min (countBeforeLoop 2 2) (min (2^1) (blocks.length - 1))
  xs.findIdx (fun y => key y == blocks[c]!)

theorem cumulative_exceeds_least : (game.least H 2).val < proposedFloor := by
  rw [least_labels]
  decide

end PrefixFloors.Counterexample
