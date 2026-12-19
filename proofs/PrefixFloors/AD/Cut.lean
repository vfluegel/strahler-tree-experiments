import PrefixFloors.AD.Strategy

namespace PrefixFloors.AD
open Std

variable {g : Game n} {p : Bool} {D : Region g} {H : Tree l} {a : Node l}
  {x y : State n l} {v : g.Vertex} {i : Label l}

/-- Pointwise Set. Only active coordinates in D can change. -/
noncomputable def raise (g : Game n) (D : Region g) (x : State n l) (i : Label l) :
    State n l := by
  classical
  exact fun u => if ha : g.active u then if D ⟨u, ha⟩ then max (x u) i else x u else x u

theorem raise_on (hd : D v) : raise g D x i v = max (x v) i := by
  simp [raise, v.property, hd]

theorem raise_to (hd : D v) (le : x v ≤ i) : raise g D x i v = i := by
  rw [raise_on hd]
  exact le_antisymm (max_le_iff.mpr ⟨le, le_refl _⟩) right_le_max

theorem raise_off (hd : ¬ D v) : raise g D x i v = x v := by
  simp [raise, v.property, hd]

theorem raise_ge (g : Game n) (D : Region g) (x : State n l) (i : Label l) :
    Below x (raise g D x i) := by
  intro u
  unfold raise
  split
  · split
    · exact left_le_max
    · exact le_refl _
  · exact le_refl _

theorem raise_below (bound : Below x y) (cut : ∀ u, D u → i ≤ y u) :
    Below (raise g D x i) y := by
  intro u
  unfold raise
  split
  next ha =>
    split
    next hd => exact max_le_iff.mpr ⟨bound u, cut ⟨u, ha⟩ hd⟩
    · exact bound u
  · exact bound u

/-- Each start can use a different opponent strategy. The first exit
condition concerns the ambient active game and the original seed. -/
def Excludes (g : Game n) (odd : Bool) (D : Region g) (x : State n l) (i : Label l) :=
  ∀ v, D v → ∃ o : g.Strategy, ∀ f : g.Strategy,
    let path := g.play f o v
    ((∀ j, D (path j)) → Wins g (!odd) path) ∧
    ∀ j, (∀ k, k ≤ j → D (path k)) → ¬ D (path (j+1)) → i ≤ x (path (j+1))

theorem core_exclusion (ha : H.Has a) (lo : ∀ u, D u → a.head ≤ x u)
    (ex : Excludes g H.odd D x a.side) (le : Below x y) (valid : Valid g true H y)
    (hd : D v) : a.side ≤ y v := by
  apply Std.not_lt.mp
  intro lt
  obtain ⟨f, good⟩ := valid.strategy
  obtain ⟨o, outcome⟩ := ex v hd
  let path := g.play f o v
  obtain ⟨lose, exit⟩ := outcome f
  have inside (j : Nat) : (∀ k, k ≤ j → D (path k)) ∧ y (path j) < a.side := by
    induction j with
    | zero => exact ⟨fun k hk => by rw [Nat.eq_zero_of_le_zero hk]; exact hd, lt⟩
    | succ j ih =>
      have lower := le_trans (lo _ (ih.1 j (Nat.le_refl _))) (le _)
      have next : y (path (j+1)) < a.side :=
        progress_cut ha ⟨lower, ih.2⟩ (good o (path j))
      refine ⟨fun k hk => ?_, next⟩
      by_cases last : k = j+1
      · rw [last]
        exact Classical.byContradiction fun no =>
          not_le_of_gt next (le_trans (exit j ih.1 no) (le _))
      · exact ih.1 k (by omega)
  have win := progress_wins valid.fits path
    (fun j => lt_of_lt_of_le (inside j).2 (le_top _)) (fun _ => good o _)
  have opp := lose (fun j => (inside j).1 j (Nat.le_refl _))
  obtain ⟨s, t, k, cyc, _⟩ := g.play_lasso f o v
  have both := (win s t k cyc).symm.trans (opp s t k cyc)
  cases h : H.odd <;> simp [h] at both

theorem core_set (ha : H.Has a) (fit : Compatible g H x)
    (mem : ∀ u, D u → a.Core (x u)) (ex : Excludes g H.odd D x a.side) :
    Compatible g H (raise g D x a.side) ∧
    completion g true H (raise g D x a.side) = completion g true H x := by
  constructor
  · intro u
    by_cases hd : D u
    · rw [raise_to hd (le_of_lt (mem u hd).2)]
      exact side_fits ha (Nat.le_succ_of_le (core_priority ha (mem u hd) (fit u)).1)
    · rw [raise_off hd]; exact fit u
  · have le := completion_ge g true H x
    exact sandwich (raise_ge _ _ _ _) (raise_below le fun _ hd =>
      core_exclusion ha (fun u hu => (mem u hu).1) ex le (completion_valid ..) hd)

end PrefixFloors.AD
