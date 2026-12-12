import PrefixFloors.Leaves
import PrefixFloors.Floors
import PrefixFloors.Worklist

namespace PrefixFloors.Strahler
open Std

/-- Number of components retained (j + 1), including zero at the empty cutoff. -/
def retained (odd : Bool) (depth q : Nat) := depth - (q + odd.toNat) / 2

def strictAt (odd : Bool) (q : Nat) := q % 2 != odd.toNat

def cut : Nat → Word → Word
  | 0, _ => []
  | _+1, [] => []
  | r+1, a :: as => a :: cut (if a = 1 then r else r+1) as

theorem cut_mono {x y : Word} (h : x ≤ y) (r) : cut r x ≤ cut r y := by
  induction x generalizing y r with
  | nil => cases r <;> simp [cut]
  | cons a xs ih =>
    cases y with
    | nil => simp at h
    | cons b ys =>
      cases r with
      | zero => simp [cut]
      | succ r =>
        rcases List.cons_le_cons_iff.mp h with lt | ⟨rfl, le⟩
        · exact List.cons_le_cons_iff.mpr (.inl lt)
        · exact List.cons_le_cons_iff.mpr (.inr ⟨rfl, ih le _⟩)

def accepts (strict : Bool) (x y : Word) : Bool :=
  if strict then decide (x < y) else decide (x ≤ y)

/-- Search the enumerated leaves from the left. findIdx returns the length on a miss. -/
def transition (xs : Domain) (r : Nat) (strict : Bool) (x : Label xs.length) : Label xs.length :=
  if h : x.val < xs.length then
    let p := cut r xs[x.val]
    ⟨xs.findIdx (fun y => accepts strict p (cut r y)), Nat.lt_succ_of_le (List.findIdx_le_length ..)⟩
  else top xs.length

theorem transition_top (xs : Domain) (r strict) :
    transition xs r strict (top xs.length) = top xs.length := by
  simp [transition, top, Fin.last]

theorem leaf_mono {xs : Domain} (sorted : xs.Pairwise (· < ·)) {i j : Nat}
    (h : i ≤ j) (hj : j < xs.length) : xs[i] ≤ xs[j] := by
  rcases Nat.eq_or_lt_of_le h with rfl | lt
  · exact le_refl _
  · exact le_of_lt (List.pairwise_iff_getElem.mp sorted _ _ _ _ lt)

theorem transition_mono {xs : Domain} (sorted : xs.Pairwise (· < ·)) (r strict)
    {x y : Label xs.length} (le : x ≤ y) : transition xs r strict x ≤ transition xs r strict y := by
  by_cases hy : y.val < xs.length
  · have hx : x.val < xs.length := Nat.lt_of_le_of_lt le hy
    have hp := cut_mono (leaf_mono sorted le hy) r
    simp only [transition, dite_eq_left hx, dite_eq_left hy, Fin.mk_le_mk]
    apply List.findIdx_le_findIdx
    intro w _ hw
    cases strict <;> simp_all only [accepts, Bool.false_eq_true, ite_false, ite_true,
      decide_eq_true_eq]
    · exact le_trans hp hw
    · exact lt_of_le_of_lt hp hw
  · simp only [transition, dite_eq_right hy]
    exact Nat.le_of_lt_succ (transition xs r strict x).isLt

def host (m e t : Nat) (odd : Bool) : Host (leaves m e t).length where
  step q := transition (leaves m e t) (retained odd (m+e) q) (strictAt odd q)
  mono _ := transition_mono (leaves_sorted ..) _ _
  step_top _ := transition_top ..

private theorem strict_bottom (b : Word) (tail : Domain) (r) :
    second (b :: tail).length ≤ transition (b :: tail) r true 0 := by
  simp [transition, second, List.findIdx_cons, accepts, not_lt_of_ge (le_refl _)]
  exact Nat.succ_le_succ (Nat.zero_le _)

theorem strict_progress (m e t r) (x : Label (leaves m e t).length) :
    second (leaves m e t).length ≤ transition (leaves m e t) r true x := by
  apply le_trans _ (transition_mono (leaves_sorted ..) r true (x := 0) (y := x) (Nat.zero_le _))
  obtain ⟨tail, ht⟩ := leaves_first m e t
  generalize leaves m e t = xs at ht ⊢
  subst xs
  exact strict_bottom _ _ _

private theorem different_root (t r) (b s : Word) :
    cut (r+1) (zeros (t+1) (1 :: b)) < cut (r+1) (zeros t (1 :: s)) := by
  induction t with
  | zero => simp [cut, List.cons_lt_cons_iff]
  | succ t ih => simpa only [zeros_succ, cut, Nat.zero_ne_one, ite_false,
      List.cons_lt_cons_self] using ih

private theorem second_fixed {b s : Word} {tail : Domain} {r}
    (lt : cut r b < cut r s) : transition (b :: s :: tail) r false (second _) = second _ := by
  have hn := not_le_of_gt lt
  apply Fin.ext
  simp [transition, second, List.findIdx_cons, accepts, hn, le_refl]

theorem second_eq_top_iff_chain (m e t) :
    second (leaves m e t).length = top _ ↔ m = 0 ∨ t = 0 := by
  constructor
  · intro eq
    cases m with
    | zero => exact .inl rfl
    | succ m =>
      cases t with
      | zero => exact .inr rfl
      | succ t =>
        obtain ⟨tail, ht⟩ := leaves_first_two m e t
        have h := congrArg Fin.val eq
        simp [second, top, ht, Fin.last] at h
  · intro c
    rw [leaves_chain m e t c]
    rfl

theorem nonstrict_second (m e t r) (h : 0 < r ∨ second (leaves m e t).length = top _) :
    transition (leaves m e t) r false (second _) = second _ := by
  rcases h with hr | eq
  · cases r with
    | zero => contradiction
    | succ r =>
      by_cases c : m = 0 ∨ t = 0
      · rw [leaves_chain m e t c]
        exact transition_top _ _ _
      · cases m with
        | zero => simp at c
        | succ m =>
          cases t with
          | zero => simp at c
          | succ t =>
            obtain ⟨tail, ht⟩ := leaves_first_two m e t
            rw [ht]
            exact second_fixed (different_root (t+1) r _ _)
  · rw [eq, transition_top]

theorem host_facts (m e t odd) :
    FloorFacts (host m e t odd) (strictAt odd) (retained odd (m+e)) where
  strict_step q h x _ := by
    change second _ ≤ transition _ _ (strictAt odd q) x
    rw [h]
    exact strict_progress ..
  survives q h cutOk := by
    change second _ ≤ transition _ _ (strictAt odd q) (second _)
    rw [h, nonstrict_second _ _ _ _ cutOk]
    exact le_refl _

def passSeed (g : Game n) (m e t : Nat) (odd : Bool) (known : Fin n → Bool) :
    State n (leaves m e t).length :=
  fun v => max (topSeed known v) (localFloor g (strictAt odd) (retained odd (m+e)) v)

/-- The concrete pass theorem for any induced total residual and effective host. -/
theorem prefix_floors_exact (g : Game n) (m e t : Nat) (odd : Bool) (known : Fin n → Bool)
    (cert : ∀ v, known v → Certified g (host m e t odd) v) (sched : Schedule n) :
    let H := host m e t odd
    let seed := passSeed g m e t odd known
    Fair (g.requirement H) seed sched →
      ∃ T, ∀ u ≥ T, run (g.requirement H) seed sched u = g.least H := by
  intro H seed fair
  exact fair_seed_exact _ (g.requirement_mono H)
    (combined_seed_below g H _ _ (host_facts m e t odd) cert) fair

theorem prefix_floors_worklist_exact (g : Game n) (m e t : Nat) (odd : Bool) (known : Fin n → Bool)
    (cert : ∀ v, known v → Certified g (host m e t odd) v)
    (xs : Nat → State n (leaves m e t).length) (seed : xs 0 = passSeed g m e t odd known)
    (steps : ∀ i, LiftStep (g.requirement (host m e t odd)) (xs i) (xs (i+1)))
    (coverage : WorklistCoverage g (host m e t odd) xs) :
    ∃ T, ∀ u ≥ T, xs u = g.least (host m e t odd) := by
  apply worklist_exact g _ xs _ steps coverage
  rw [seed]
  exact combined_seed_below g _ _ _ (host_facts m e t odd) cert

end PrefixFloors.Strahler
