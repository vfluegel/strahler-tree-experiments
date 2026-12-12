import Init

namespace PrefixFloors
open Std

/-- Ranks of the finite leaves followed by TOP at rank l. -/
abbrev Label (l : Nat) := Fin (l + 1)
abbrev State (n l : Nat) := Fin n → Label l
def top (l : Nat) : Label l := Fin.last l
def Below (x y : State n l) := ∀ v, x v ≤ y v

structure Host (l : Nat) where
  step : Nat → Label l → Label l
  mono : ∀ q {x y}, x ≤ y → step q x ≤ step q y
  step_top : ∀ q, step q (top l) = top l

/-- The active set can change between passes. Totality is required only inside it. -/
structure Game (n : Nat) where
  active : Fin n → Bool
  edges : Fin n → List (Fin n)
  total : ∀ v, active v → ∃ w ∈ edges v, active w
  owned : Fin n → Bool
  priority : Fin n → Nat

def Game.succ (g : Game n) (v : Fin n) := (g.edges v).filter g.active

def extremum (owned : Bool) (f : α → Label l) (ws : List α) : Label l :=
  if owned then ws.foldr (fun w => min (f w)) (top l)
  else ws.foldr (fun w => max (f w)) 0

theorem extremum_mono (owned : Bool) {f h : α → Label l} (le : ∀ w, f w ≤ h w)
    (ws : List α) : extremum owned f ws ≤ extremum owned h ws := by
  induction ws with
  | nil => cases owned <;> exact le_refl _
  | cons w ws ih =>
    cases owned <;> simp only [extremum, Bool.false_eq_true, ite_false, ite_true,
      List.foldr_cons] at ih ⊢
    · exact max_le_iff.mpr ⟨le_trans (le w) left_le_max, le_trans ih right_le_max⟩
    · exact le_min_iff.mpr ⟨le_trans min_le_left (le w), le_trans min_le_right ih⟩

theorem le_minimum {f : α → Label l} {a : Label l} {ws : List α}
    (h : ∀ w ∈ ws, a ≤ f w) : a ≤ extremum true f ws := by
  induction ws with
  | nil => exact Nat.le_of_lt_succ a.isLt
  | cons w ws ih =>
    exact le_min_iff.mpr ⟨h w (by simp), ih (fun z hz => h z (by simp [hz]))⟩

theorem le_maximum {f : α → Label l} {w : α} {ws : List α} (hw : w ∈ ws) :
    f w ≤ extremum false f ws := by
  induction ws with
  | nil => simp at hw
  | cons z ws ih =>
    rcases List.mem_cons.mp hw with rfl | ht
    · exact left_le_max
    · exact le_trans (ih ht) right_le_max

theorem minimum_le {f : α → Label l} {w : α} {ws : List α} (hw : w ∈ ws) :
    extremum true f ws ≤ f w := by
  induction ws with
  | nil => simp at hw
  | cons z ws ih =>
    rcases List.mem_cons.mp hw with rfl | ht
    · exact min_le_left
    · exact le_trans min_le_right (ih ht)

theorem maximum_le {f : α → Label l} {a : Label l} {ws : List α}
    (h : ∀ w ∈ ws, f w ≤ a) : extremum false f ws ≤ a := by
  induction ws with
  | nil => exact Nat.zero_le _
  | cons w ws ih =>
    exact max_le_iff.mpr ⟨h w (by simp), ih (fun z hz => h z (by simp [hz]))⟩

def Game.requirement (g : Game n) (H : Host l) (x : State n l) (v : Fin n) : Label l :=
  if g.active v then extremum (g.owned v) (fun w => H.step (g.priority v) (x w)) (g.succ v)
  else 0

theorem Game.requirement_mono (g : Game n) (H : Host l) {x y : State n l} (h : Below x y) :
    Below (g.requirement H x) (g.requirement H y) := by
  intro v
  unfold requirement
  split
  · exact extremum_mono _ (fun w => H.mono _ (h w)) _
  · exact le_refl _

variable (R : State n l → State n l)
def Valid (x : State n l) := Below (R x) x
def lift (select : Fin n → Bool) (x : State n l) : State n l :=
  fun v => if select v then max (x v) (R x v) else x v

theorem valid_iff_fixed {x : State n l} : Valid R x ↔ lift R (fun _ => true) x = x := by
  constructor
  · intro h
    funext v
    exact le_antisymm (max_le_iff.mpr ⟨le_refl _, h v⟩) left_le_max
  · intro h v
    have := congrFun h v
    exact this ▸ (right_le_max : R x v ≤ max (x v) (R x v))

abbrev Schedule (n : Nat) := Nat → Fin n → Bool

def run (R : State n l → State n l) (seed : State n l) (schedule : Schedule n) : Nat → State n l
  | 0 => seed
  | t+1 => lift R (schedule t) (run R seed schedule t)

/-- Weak fairness: a continuously enabled vertex must eventually be serviced.
A finite worklist run is extended by idle steps after it returns. -/
def Fair (seed : State n l) (schedule : Schedule n) : Prop :=
  ∀ t v, (∀ u ≥ t, run R seed schedule u v < R (run R seed schedule u) v) →
    ∃ u ≥ t, schedule u v = true

private theorem run_increases (seed : State n l) (sched : Schedule n) {t u : Nat} (h : t ≤ u) :
    Below (run R seed sched t) (run R seed sched u) := by
  induction h with
  | refl => exact fun _ => le_refl _
  | step _ ih =>
    intro v
    apply le_trans (ih v)
    simp only [run, lift]
    split
    · exact left_le_max
    · exact le_refl _

private theorem coordinate_stable (f : Nat → Label l) (inc : ∀ t u, t ≤ u → f t ≤ f u)
    (t : Nat) : ∃ T ≥ t, ∀ u ≥ T, f u = f T := by
  classical
  by_cases h : ∃ u ≥ t, f t < f u
  · obtain ⟨u, htu, hu⟩ := h
    obtain ⟨T, huT, eq⟩ := coordinate_stable f inc u
    exact ⟨T, Nat.le_trans htu huT, eq⟩
  · exact ⟨t, Nat.le_refl _, fun u hu => le_antisymm
      (Std.not_lt.mp (fun hlt => h ⟨u, hu, hlt⟩)) (inc t u hu)⟩
termination_by l - (f t).val
decreasing_by
  have lt : (f t).val < (f u).val := hu
  have _ := (f u).isLt
  omega

theorem eventually_constant (xs : Nat → State n l) (inc : ∀ t u, t ≤ u → Below (xs t) (xs u)) :
    ∃ T, ∀ u ≥ T, xs u = xs T := by
  classical
  have stable (v : Fin n) := coordinate_stable (fun t => xs t v) (fun _ _ h => inc _ _ h v) 0
  let time (v : Fin n) := (stable v).choose
  have eq (v : Fin n) := (stable v).choose_spec.2
  let times := (List.finRange n).map time
  let T := (0 :: times).max (by simp)
  have bound (v : Fin n) : time v ≤ T := by
    have mem : time v ∈ times := List.mem_map.mpr ⟨v, List.mem_finRange v, rfl⟩
    exact List.le_max_of_mem (by simp [mem] : time v ∈ 0 :: times)
  exact ⟨T, fun u hu => funext fun v =>
    (eq v u (Nat.le_trans (bound v) hu)).trans (eq v T (bound v)).symm⟩

theorem fair_run_valid {seed : State n l} {sched : Schedule n} (fair : Fair R seed sched) :
    ∃ T, Valid R (run R seed sched T) ∧ ∀ u ≥ T, run R seed sched u = run R seed sched T := by
  obtain ⟨T, eq⟩ := eventually_constant _ (fun _ _ => run_increases R seed sched)
  refine ⟨T, ?_, eq⟩
  intro v
  apply Std.not_lt.mp
  intro bad
  obtain ⟨u, hu, served⟩ := fair T v (fun u hu => by rw [eq u hu]; exact bad)
  have noChange := congrFun ((eq (u+1) (by omega)).trans (eq u hu).symm) v
  simp only [run, lift, served, ite_true] at noChange
  rw [eq u hu] at noChange
  exact (not_le_of_gt bad) (noChange ▸ (right_le_max : R _ v ≤ max _ (R _ v)))

def MonotoneRequirement := ∀ {x y}, Below x y → Below (R x) (R y)

theorem run_bounded (mono : MonotoneRequirement R) {seed bound : State n l}
    (hs : Below seed bound) (hb : Valid R bound) (sched : Schedule n) (t : Nat) :
    Below (run R seed sched t) bound := by
  induction t with
  | zero => exact hs
  | succ t ih =>
    intro v
    simp only [run, lift]
    split
    · exact max_le_iff.mpr ⟨ih v, le_trans (mono ih v) (hb v)⟩
    · exact ih v

private theorem exists_least (mono : MonotoneRequirement R) :
    ∃ x, Valid R x ∧ ∀ y, Valid R y → Below x y := by
  let cold : State n l := fun _ => 0
  let all : Schedule n := fun _ _ => true
  obtain ⟨t, valid, _⟩ := fair_run_valid R (seed := cold) (sched := all)
    (fun t _ _ => ⟨t, Nat.le_refl _, rfl⟩)
  exact ⟨_, valid, fun _ hy => run_bounded R mono (fun _ => Nat.zero_le _) hy all t⟩

noncomputable def mu (mono : MonotoneRequirement R) := (exists_least R mono).choose

noncomputable abbrev Game.least (g : Game n) (H : Host l) := mu (g.requirement H) (g.requirement_mono H)

theorem mu_valid (mono : MonotoneRequirement R) : Valid R (mu R mono) :=
  (exists_least R mono).choose_spec.1

theorem mu_least (mono : MonotoneRequirement R) {y} (h : Valid R y) : Below (mu R mono) y :=
  (exists_least R mono).choose_spec.2 y h

theorem fair_seed_exact (mono : MonotoneRequirement R) {seed sched}
    (hs : Below seed (mu R mono)) (fair : Fair R seed sched) :
    ∃ T, ∀ u ≥ T, run R seed sched u = mu R mono := by
  obtain ⟨T, hv, eq⟩ := fair_run_valid R fair
  have lo := mu_least R mono hv
  have hi := run_bounded R mono hs (mu_valid R mono) sched T
  exact ⟨T, fun u hu => (eq u hu).trans (funext fun v => le_antisymm (hi v) (lo v))⟩

theorem seed_max_below {x y bound : State n l} (hx : Below x bound) (hy : Below y bound) :
    Below (fun v => max (x v) (y v)) bound :=
  fun v => max_le_iff.mpr ⟨hx v, hy v⟩

end PrefixFloors
