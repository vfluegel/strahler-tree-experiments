import PrefixFloors.AD.Reach
import PrefixFloors.AD.Tree

namespace PrefixFloors.AD
open Std

variable {g : Game n} {p : Bool} {D : Region g} {H : Tree l}
  {x y : State n l} {v : g.Vertex} {i : Label l}

def Compatible (g : Game n) (H : Tree l) (x : State n l) :=
  ∀ v : g.Vertex, H.Fits (x v) (g.priority v)

def Down (g : Game n) (p : Bool) (D : Region g) (x : State n l) (i : Label l) :=
  Reach g p D (fun w => x w ≤ i) (fun w => x w < i)

def Check (g : Game n) (p : Bool) (H : Tree l) (D : Region g)
    (x : State n l) (v : g.Vertex) :=
  match H.pos (x v) with
  | .regular a => Pre g p D v (fun w => x w < a.side)
  | .lazy _ => Down g p D x (x v) v
  | .top => True

structure Valid (g : Game n) (p : Bool) (H : Tree l) (x : State n l) : Prop where
  fits : Compatible g H x
  check : ∀ v, Check g p H (whole g) x v

theorem check_lower (le : Below x y) (eq : x v = y v) (h : Check g p H D y v) :
    Check g p H D x v := by
  unfold Check at h ⊢
  rw [eq]
  cases pos : H.pos (y v) <;> rw [pos] at h
  · exact Pre.map h fun w _ hw => lt_of_le_of_lt (le w) hw
  · exact Reach.mono h (fun w hw => le_trans (le w) hw)
      (fun w hw => lt_of_le_of_lt (le w) hw)
  · trivial

/-- Least accepting rank at or beyond the cursor. A cursor past the end
is never needed in a lift. -/
private theorem first_exists (H : Tree l) (q start : Nat) :
    ∃ i : Label l, H.Fits i q ∧ (start ≤ i.val ∨ i = top l) ∧
      ∀ j : Label l, start ≤ j.val → H.Fits j q → i ≤ j := by
  classical
  let ok (j : Label l) := H.Fits j q ∧ (start ≤ j.val ∨ j = top l)
  let xs := (List.finRange (l+1)).filter (fun j => decide (ok j))
  have mem (j : Label l) : j ∈ xs ↔ ok j := by simp [xs]
  have yes : top l ∈ xs := (mem _).mpr ⟨by unfold Tree.Fits; rw [H.atTop]; trivial, .inr rfl⟩
  let i := xs.min (List.ne_nil_of_mem yes)
  have hi := (mem i).mp (List.min_mem ..)
  exact ⟨i, hi.1, hi.2, fun j hj fit => List.min_le_of_mem ((mem j).mpr ⟨fit, .inl hj⟩)⟩

noncomputable def first (H : Tree l) (q start : Nat) := (first_exists H q start).choose

theorem first_fits (H : Tree l) (q start : Nat) : H.Fits (first H q start) q :=
  (first_exists H q start).choose_spec.1

theorem first_ge (H : Tree l) (q : Nat) {s} (hs : s ≤ l) : s ≤ (first H q s).val := by
  rcases (first_exists H q s).choose_spec.2.1 with h | h
  · exact h
  · unfold first; rw [h]; exact hs

theorem first_le {q s} (lo : s ≤ i.val) (fit : H.Fits i q) : first H q s ≤ i :=
  (first_exists H q s).choose_spec.2.2 i lo fit

/-- Incompatible initial coordinates start searching at their own rank.
For a compatible seed every failing test advances strictly. -/
noncomputable def short (g : Game n) (p : Bool) (H : Tree l) (x : State n l) :
    State n l := by
  classical
  exact fun v =>
    if ha : g.active v then
      if H.Fits (x v) (g.priority v) then
        if Check g p H (whole g) x ⟨v, ha⟩ then x v
        else first H (g.priority v) ((x v).val + 1)
      else first H (g.priority v) (x v).val
    else x v

theorem short_below (h : Below x y) (valid : Valid g p H y) : Below (short g p H x) y := by
  classical
  intro v
  unfold short
  split
  next ha =>
    let u : g.Vertex := ⟨v, ha⟩
    split
    · split
      · exact h v
      next bad =>
        have lt : x v < y v :=
          lt_of_le_of_ne (h v) fun eq => bad (check_lower h eq (valid.check u))
        exact first_le lt (valid.fits u)
    · exact first_le (h v) (valid.fits u)
  · exact h v

/-- On compatible labels the inflationary lift is exactly the C edit.
A selected failure advances one compatible position in the snapshot. -/
theorem short_step (fit : Compatible g H x) (select : Fin n → Bool) (v : g.Vertex) :
    let y := lift (short g p H) select x
    H.Fits (y v) (g.priority v) ∧
    ((select v ∧ ¬ Check g p H (whole g) x v) →
      x v < y v ∧ y v = first H (g.priority v) ((x v).val+1)) ∧
    (¬ (select v ∧ ¬ Check g p H (whole g) x v) → y v = x v) := by
  classical
  intro y
  by_cases fail : select v ∧ ¬ Check g p H (whole g) x v
  · have lt : x v < top l :=
      lt_of_le_of_ne (le_top _) (fun eq => fail.2 (by simp [Check, eq, H.atTop]))
    have gt : x v < first H (g.priority v) ((x v).val+1) := first_ge _ _ lt
    have eq : y v = first H (g.priority v) ((x v).val+1) := by
      simp only [y, lift, fail.1, ite_true, short, v.property, dite_true, fit v,
        ite_eq_right fail.2, max_eq_ite, ite_eq_right (not_le_of_gt gt)]
    exact ⟨eq ▸ first_fits .., fun _ => ⟨eq ▸ gt, eq⟩, fun h => (h fail).elim⟩
  · have eq : y v = x v := by
      by_cases sel : select v
      · have ok := Classical.byContradiction (fun h => fail ⟨sel, h⟩)
        simp [y, lift, short, v.property, fit v, ok, max_eq_ite]
      · simp [y, lift, sel]
    exact ⟨eq ▸ fit v, fun h => (fail h).elim, fun _ => eq⟩

theorem short_compatible (fit : Compatible g H x) (s : Schedule n) (t : Nat) :
    Compatible g H (run (short g p H) x s t) := by
  induction t with
  | zero => exact fit
  | succ t ih => exact fun v => (short_step (p := p) ih (s t) v).1

theorem stable_valid (h : PrefixFloors.Valid (short g p H) x) : Valid g p H x := by
  classical
  have good (v : g.Vertex) : H.Fits (x v) (g.priority v) ∧ Check g p H (whole g) x v := by
    have le := h v
    simp only [short, v.property, dite_true] at le
    split at le
    next fit =>
      refine ⟨fit, ?_⟩
      split at le
      · assumption
      next bad =>
        have ne : x v ≠ top l := by
          intro eq
          apply bad
          simp [Check, eq, H.atTop]
        have lt : x v < top l := lt_of_le_of_ne (le_top _) ne
        exact False.elim (not_le_of_gt (show x v < first H (g.priority v) ((x v).val+1)
          from first_ge H _ lt) le)
    next bad =>
      have eq := le_antisymm le (show x v ≤ first H (g.priority v) (x v).val
        from first_ge H _ (le_top _))
      exact (bad (eq ▸ first_fits H (g.priority v) (x v).val)).elim
  exact ⟨fun v => (good v).1, fun v => (good v).2⟩

theorem short_run_bounds (s : Schedule n) (h : Below x y) (valid : Valid g p H y) (t : Nat) :
    Below x (run (short g p H) x s t) ∧ Below (run (short g p H) x s t) y := by
  induction t with
  | zero => exact ⟨fun _ => le_refl _, h⟩
  | succ t ih =>
    constructor <;> intro v <;> simp only [run, lift] <;> split
    · exact le_trans (ih.1 v) left_le_max
    · exact ih.1 v
    · exact max_le_iff.mpr ⟨ih.2 v, short_below ih.2 valid v⟩
    · exact ih.2 v

theorem all_top (g : Game n) (p : Bool) (H : Tree l) :
    Valid g p H (fun _ => top l) := by
  constructor
  · intro v; simp [Tree.Fits, H.atTop, Position.accepts]
  · intro v; simp [Check, H.atTop]

private theorem completion_exists (g : Game n) (p : Bool) (H : Tree l) (x : State n l) :
    ∃ y, Below x y ∧ Valid g p H y ∧ ∀ z, Below x z → Valid g p H z → Below y z := by
  let s : Schedule n := fun _ _ => true
  obtain ⟨t, h, _⟩ := fair_run_valid (short g p H) (seed := x) (sched := s)
    (fun t _ _ => ⟨t, Nat.le_refl _, rfl⟩)
  exact ⟨_, (short_run_bounds s (x := x) (fun _ => le_top _) (all_top g p H) t).1,
    stable_valid h, fun _ le valid => (short_run_bounds s le valid t).2⟩

noncomputable def completion (g : Game n) (p : Bool) (H : Tree l) (x : State n l) :=
  (completion_exists g p H x).choose

noncomputable abbrev cold (g : Game n) (p : Bool) (H : Tree l) :=
  completion g p H (fun _ => 0)

theorem completion_ge (g : Game n) (p : Bool) (H : Tree l) (x : State n l) :
    Below x (completion g p H x) := (completion_exists g p H x).choose_spec.1

theorem completion_valid (g : Game n) (p : Bool) (H : Tree l) (x : State n l) :
    Valid g p H (completion g p H x) := (completion_exists g p H x).choose_spec.2.1

theorem completion_least (le : Below x y) (valid : Valid g p H y) :
    Below (completion g p H x) y := (completion_exists g p H x).choose_spec.2.2 y le valid

theorem cold_least (valid : Valid g p H y) : Below (cold g p H) y :=
  completion_least (fun _ => Nat.zero_le _) valid

theorem sandwich (lo : Below x y) (hi : Below y (completion g p H x)) :
    completion g p H y = completion g p H x := by
  funext v
  exact le_antisymm (completion_least hi (completion_valid ..) v)
    (completion_least (fun w => le_trans (lo w) (completion_ge g p H y w)) (completion_valid ..) v)

theorem short_exact {s : Schedule n} (fair : Fair (short g p H) x s) :
    ∃ t, ∀ u ≥ t, run (short g p H) x s u = completion g p H x := by
  obtain ⟨t, h, eq⟩ := fair_run_valid _ fair
  have bounds := short_run_bounds s (completion_ge g p H x) (completion_valid ..) t
  exact ⟨t, fun u hu => (eq u hu).trans (funext fun v =>
    le_antisymm (bounds.2 v) (completion_least bounds.1 (stable_valid h) v))⟩

theorem continue_exact {s : Schedule n} (bound : Below x (cold g p H))
    (fair : Fair (short g p H) x s) :
    ∃ t, ∀ u ≥ t, run (short g p H) x s u = cold g p H := by
  obtain ⟨t, eq⟩ := short_exact fair
  exact ⟨t, fun u hu => (eq u hu).trans (sandwich (fun _ => Nat.zero_le _) bound)⟩

end PrefixFloors.AD
