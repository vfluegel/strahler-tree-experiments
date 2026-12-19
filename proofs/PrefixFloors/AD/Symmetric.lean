import PrefixFloors.AD.Trace
import PrefixFloors.AD.Export

namespace PrefixFloors.AD
open Std

/-- Only active coordinates are represented in C. The extension off
the domain is zero, so it is below every global solution. -/
def initial (g : Game n) (H : Tree l) : State n l :=
  fun u => if g.active u then assign H.root (g.priority u) else 0

def Covers (g : Game n) (H : Tree l) :=
  ∀ u : g.Vertex, g.priority u ≤ H.root.level

noncomputable def start (g : Game n) (H : Tree l) (K : Tree m) : Frame g l m :=
  ⟨true, false, H, K, H.root, K.root, whole g, initial g H,
    move g K (whole g) (initial g K) K.root.tail (fun _ => False)⟩

variable {g : Game n} {H : Tree l} {K : Tree m} {p : Bool}
  {z : Answer g l m} {x : State n l} {y : State n m}

theorem initial_core (cover : Covers g H) (u : g.Vertex) :
    initial g H u < H.root.side := by
  have ht : H.root.head < H.root.tail := Nat.le_of_eq H.root.next.symm
  have h := cover u
  simp only [initial, u.property, ite_true, assign]
  split
  · exact lt_trans ht H.root.room
  next ne => rw [ite_eq_left (Nat.lt_of_le_of_ne h ne)]; exact H.root.room

theorem initial_band (cover : Covers g H) (p : Bool) :
    Band g p H (whole g) H.root (initial g H) := by
  have eq (u : g.Vertex) :
      initial g H u = first H (g.priority u) H.root.head.val := by
    simp only [initial, u.property, ite_true]
    exact assign_first H.atRoot (Nat.le_succ_of_le (cover u))
  refine ⟨⟨fun u => by rw [eq]; exact first_fits .., ?_⟩, H.atRoot, ?_,
    fun u _ => le_of_lt (initial_core cover u), fun _ _ _ _ no => (no trivial).elim⟩
  · intro v
    by_cases active : g.active v
    · let u : g.Vertex := ⟨v, active⟩
      change initial g H u ≤ cold g p H u
      rw [eq, H.start]
      exact first_le (Nat.zero_le _) ((completion_valid g p H _).fits u)
    · simp only [initial, ite_eq_right active]; exact Nat.zero_le _
  · intro u _
    rw [H.start]; exact Nat.zero_le _

theorem start_entry (cover : Covers g H) (adjacent : K.root.level = H.root.level + 1) :
    Entry (start g H K) := by
  have low (u : g.Vertex) : g.priority u < K.root.level := by
    rw [adjacent]; exact Nat.lt_succ_of_le (cover u)
  have both : Covers g K := fun u => Nat.le_of_lt (low u)
  have b := initial_band both false
  let T : Region g := fun _ => False
  have empty : Attr g false (whole g) T = T := by
    funext u
    apply propext
    refine ⟨fun h => ?_, fun h => False.elim h⟩
    obtain ⟨_, ht⟩ := target_nonempty (whole_total g) h
    exact ht
  have advance := b.move (T := T) (K.atTail K.atRoot) K.root.room
    (fun u hd lt => (Nat.ne_of_lt (low u)) (tail_target b hd (lt_of_le_of_lt (b.below _) lt)))
  rw [empty] at advance
  have parity : H.odd ≠ K.odd := by
    intro same
    have a := H.parity H.atRoot
    have c := K.parity K.atRoot
    rw [same] at a
    omega
  refine ⟨⟨show true ≠ false by decide, parity, adjacent, whole_total g, initial_band cover true,
    b.after advance, ?_⟩, fun u _ => initial_core cover u⟩
  intro u _
  have le : K.root.tail ≤ initial g K u := by
    simp [initial, u.property, assign, low u, Nat.ne_of_lt (low u)]
  exact move_past (g := g) (D := whole g) (T := T) (H := K) (v := u) trivial
    (fun h => h) le (lt_of_lt_of_le K.root.room (le_top _))

theorem symmetric_exists (cover : Covers g H) (adjacent : K.root.level = H.root.level + 1) :
    ∃ z, Solve g (start g H K) z :=
  solve_exists (start_entry cover adjacent)

/-- Raw labels are bounds. No validity assumption or verifier is needed
for either input to continuation. -/
theorem symmetric_bounds (cover : Covers g H) (adjacent : K.root.level = H.root.level + 1)
    (trace : Solve g (start g H K) z) :
    Safe g true H z.x ∧ Safe g false K z.y ∧
    (∀ u, ¬ z.sep u → z.x u = top l) ∧ (∀ u, z.sep u → z.y u = top m) := by
  have h := solve_safe trace (start_entry cover adjacent)
  exact ⟨h.left.toSafe, h.right.toSafe, fun u no => (h.outside u trivial no).trans H.finish,
    fun u hu => (h.inside u hu).trans K.finish⟩

structure CertifiedPair (g : Game n) (H : Tree l) (K : Tree m) (sep : Region g)
    (x : State n l) (y : State n m) : Prop where
  leftExact : x = cold g true H
  rightExact : y = cold g false K
  leftValid : Valid g true H x
  rightValid : Valid g false K y
  leftWins : Dominion g H.odd (fun v => x v < top l)
  rightWins : Dominion g.swap K.odd (fun v => y v < top m)
  leftTree : Decomposition g true H x H.root
  rightTree : Decomposition g false K y K.root
  lower : ∀ u : g.Vertex, x u < top l → sep u
  higher : ∀ u : g.Vertex, y u < top m → ¬ sep u

theorem certify (cover : Covers g H) (adjacent : K.root.level = H.root.level + 1)
    (trace : Solve g (start g H K) z) (left : x = cold g true H) (right : y = cold g false K) :
    CertifiedPair g H K z.sep x y := by
  subst x y
  obtain ⟨hx, hy, outside, inside⟩ := symmetric_bounds cover adjacent trace
  have vx := (cold_least_valid g true H).toValid
  have vy := (cold_least_valid g false K).toValid
  refine ⟨rfl, rfl, vx, vy, finite_dominion vx, other_dominion vy,
    (materialize g true H).1, (materialize g false K).1, ?_, ?_⟩
  · intro u lt
    exact Classical.byContradiction fun no =>
      not_le_of_gt lt (le_trans (le_of_eq (outside u no).symm) (hx.below u))
  · intro u lt hu
    exact not_le_of_gt lt (le_trans (le_of_eq (inside u hu).symm) (hy.below u))

private theorem at_stop {s : Schedule n} {i : Nat} (seed : Safe g p H x)
    (stop : ∀ u, Check g p H (whole g) (run (short g p H) x s i) u) :
    run (short g p H) x s i = cold g p H := by
  have valid : Valid g p H (run (short g p H) x s i) :=
    ⟨short_compatible seed.fits s i, stop⟩
  have bound := (short_run_bounds s seed.below (completion_valid ..) i).2
  exact funext fun v => le_antisymm (bound v) (cold_least valid v)

/-- Exactness at any two empty failure sets, even before invoking fairness. -/
theorem symmetric_terminal (cover : Covers g H) (adjacent : K.root.level = H.root.level + 1)
    (trace : Solve g (start g H K) z) {s t : Schedule n} {i j : Nat}
    (left : ∀ u, Check g true H (whole g) (run (short g true H) z.x s i) u)
    (right : ∀ u, Check g false K (whole g) (run (short g false K) z.y t j) u) :
    CertifiedPair g H K z.sep (run (short g true H) z.x s i) (run (short g false K) z.y t j) := by
  obtain ⟨hx, hy, _⟩ := symmetric_bounds cover adjacent trace
  exact certify cover adjacent trace (at_stop hx left) (at_stop hy right)

/-- The two continuations may use different fair schedules and stop at
different rounds. Stopped runs are extended by idle steps. -/
theorem symmetric_exact (cover : Covers g H) (adjacent : K.root.level = H.root.level + 1)
    (trace : Solve g (start g H K) z) {s t : Schedule n}
    (left : Fair (short g true H) z.x s) (right : Fair (short g false K) z.y t) :
    ∃ i j, ∀ u ≥ i, ∀ v ≥ j, CertifiedPair g H K z.sep
      (run (short g true H) z.x s u) (run (short g false K) z.y t v) := by
  obtain ⟨hx, hy, _⟩ := symmetric_bounds cover adjacent trace
  obtain ⟨i, hi⟩ := continue_exact hx.below left
  obtain ⟨j, hj⟩ := continue_exact hy.below right
  exact ⟨i, j, fun u hu v hv => certify cover adjacent trace (hi u hu) (hj v hv)⟩

theorem symmetric_rounds (cover : Covers g H) (adjacent : K.root.level = H.root.level + 1)
    (trace : Solve g (start g H K) z) :
    ∃ i j, ∀ u ≥ i, ∀ v ≥ j, CertifiedPair g H K z.sep
      (run (short g true H) z.x (fun _ _ => true) u)
      (run (short g false K) z.y (fun _ _ => true) v) :=
  symmetric_exact cover adjacent trace (fun i _ _ => ⟨i, Nat.le_refl _, rfl⟩)
    (fun j _ _ => ⟨j, Nat.le_refl _, rfl⟩)

end PrefixFloors.AD
