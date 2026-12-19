import PrefixFloors.AD.Completion

namespace PrefixFloors.AD
open Std

variable {g : Game n} {p q : Bool} {D : Region g} {H : Tree l} {a : Node l}
  {x : State n l} {v w : g.Vertex}

private theorem least_time {P : Nat → Prop} (yes : ∃ i, P i) :
    ∃ i, P i ∧ ∀ j, P j → i ≤ j := by
  classical
  obtain ⟨k, hk⟩ := yes
  let xs := (List.range (k+1)).filter (fun j => decide (P j))
  have mem (j : Nat) : j ∈ xs ↔ j ≤ k ∧ P j := by simp [xs, Nat.lt_succ_iff]
  have h := (mem k).mpr ⟨Nat.le_refl _, hk⟩
  let i := xs.min (List.ne_nil_of_mem h)
  have hi := (mem i).mp (List.min_mem ..)
  refine ⟨i, hi.2, fun j hj => ?_⟩
  by_cases le : j ≤ k
  · exact List.min_le_of_mem ((mem j).mpr ⟨le, hj⟩)
  · exact Nat.le_trans hi.1 (by omega)

noncomputable def rank (g : Game n) (p : Bool) (D : Region g)
    (x : State n l) (v : g.Vertex) : Nat := by
  classical
  exact if h : Down g p D x (x v) v then (least_time h).choose else 0

def Progress (g : Game n) (p : Bool) (H : Tree l) (D : Region g)
    (x : State n l) (v w : g.Vertex) :=
  match H.pos (x v) with
  | .regular a => x w < a.side
  | .lazy _ => x w < x v ∨ (x w = x v ∧ rank g p D x w < rank g p D x v)
  | .top => True

theorem progress_pre (tot : Total g D) (hd : D v) (h : Check g p H D x v) :
    Pre g p D v (Progress g p H D x v) := by
  classical
  unfold Check at h
  unfold Progress
  cases pos : H.pos (x v) <;> simp only [pos] at h ⊢
  · exact h
  · change Down g p D x (x v) v at h
    have stage : Stage g p D (fun u => x u ≤ x v) (fun u => x u < x v) (rank g p D x v) v := by
      unfold rank
      rw [dite_eq_left h]
      exact (least_time h).choose_spec.1
    cases t : rank g p D x v with
    | zero =>
      rw [t] at stage
      exact (lt_irrefl stage.2).elim
    | succ k =>
      rw [t] at stage
      rcases stage with ⟨_, bad | ⟨_, hp⟩⟩
      · exact (lt_irrefl bad).elim
      apply hp.map
      intro u _ hu
      have reach : Down g p D x (x v) u := ⟨k, hu⟩
      have le : x u ≤ x v :=
        Reach.induct reach (C := fun z => x z ≤ x v)
          (fun _ _ lt => le_of_lt lt) (fun _ _ hs _ => hs)
      by_cases eq : x u = x v
      · refine .inr ⟨eq, ?_⟩
        rw [← eq] at reach hu
        unfold rank
        rw [dite_eq_left reach]
        exact Nat.lt_succ_of_le ((least_time reach).choose_spec.2 k hu)
      · exact .inl (lt_of_le_of_ne le eq)
  · exact ⟨fun _ => by
      obtain ⟨u, hu⟩ := tot v hd
      exact ⟨u, hu, trivial⟩, fun _ _ _ => trivial⟩

theorem progress_cut (ha : H.Has a) (mem : a.Core (x v))
    (h : Progress g p H D x v w) : x w < a.side := by
  unfold Progress at h
  cases pos : H.pos (x v) <;> rw [pos] at h
  · exact lt_of_lt_of_le h (core_nested ha mem pos)
  · rcases h with lt | ⟨eq, _⟩
    · exact lt_trans lt mem.2
    · exact eq ▸ mem.2
  · exact (not_le_of_gt mem.2 (H.onlyTop _ pos ▸ le_top _)).elim

theorem progress_finite (h : Progress g p H D x v w) (fin : x v < top l) :
    x w < top l := by
  rw [← H.finish] at fin ⊢
  exact progress_cut H.atRoot ⟨by rw [H.start]; exact Nat.zero_le _, fin⟩ h

/-- On a cycle choose the least label, breaking ties by the least
attractor stage. The minimizer must be regular. -/
theorem progress_wins (fit : Compatible g H x) (path : Nat → g.Vertex)
    (finite : ∀ i, x (path i) < top l)
    (step : ∀ i, Progress g p H D x (path i) (path (i+1))) :
    Wins g H.odd path := by
  classical
  intro s t k cycle
  let times := List.range' s (t-s)
  have mem {i} : i ∈ times ↔ s ≤ i ∧ i < t := by
    have := cycle.left
    have := cycle.right
    simp [times, List.mem_range'_1, Nat.add_sub_of_le (show s ≤ t by omega)]
  have kmem := mem.mpr ⟨cycle.left, cycle.right⟩
  let label := fun i => x (path i)
  let depth := fun i => rank g p D x (path i)
  let j := times.minOn label (List.ne_nil_of_mem kmem)
  have hj : j ∈ times := List.minOn_mem ..
  let ties := times.filter (fun i => decide (label i = label j))
  have tie {i} : i ∈ ties ↔ i ∈ times ∧ label i = label j := by simp [ties]
  let m := ties.minOn depth (List.ne_nil_of_mem (tie.mpr ⟨hj, rfl⟩))
  obtain ⟨hm, eq⟩ := tie.mp (show m ∈ ties from List.minOn_mem ..)
  have low (i) (hi : i ∈ times) : label m ≤ label i := by
    rw [eq]
    exact List.apply_minOn_le_of_mem hi
  have sm := (mem.mp hm).1
  have mt := (mem.mp hm).2
  have head : ∃ a, H.pos (label m) = .regular a := by
    cases pos : H.pos (label m) with
    | regular a => exact ⟨a, rfl⟩
    | top => exact (ne_of_lt (finite m) (H.onlyTop _ pos)).elim
    | lazy d =>
      have next : ∃ i, i ∈ times ∧ path (m+1) = path i := by
        by_cases last : m+1 = t
        · exact ⟨s, mem.mpr ⟨Nat.le_refl _, by omega⟩, last ▸ cycle.loop.symm⟩
        · exact ⟨m+1, mem.mpr ⟨by omega, by omega⟩, rfl⟩
      obtain ⟨i, hi, same⟩ := next
      have e := step m
      unfold Progress at e
      rw [same, show H.pos (x (path m)) = .lazy d from pos] at e
      rcases e with lt | ⟨leq, lt⟩
      · exact (not_le_of_gt lt (low i hi)).elim
      · have hit := (tie (i := i)).mpr ⟨hi, leq.trans eq⟩
        exact (not_le_of_gt lt (List.apply_minOn_le_of_mem (f := depth) hit)).elim
  obtain ⟨a, pos⟩ := head
  have ha := H.head pos
  have atHead := H.atHead pos
  have start : label m < a.side := by
    rw [atHead]
    exact lt_trans (show a.head < a.tail from Nat.le_of_eq a.next.symm) a.room
  have interval (i j) (si : s ≤ i) (ij : i ≤ j) (jt : j ≤ t)
      (base : label i < a.side) : label j < a.side := by
    induction ij with
    | refl => exact base
    | step le ih =>
      apply progress_cut ha _ (step _)
      unfold Node.Core
      rw [← atHead]
      exact ⟨low _ (mem.mpr ⟨Nat.le_trans si le, jt⟩), ih (by omega)⟩
  have bound : label k < a.side := by
    by_cases mk : m ≤ k
    · exact interval m k sm mk (Nat.le_of_lt cycle.right) start
    have last := interval m t sm (Nat.le_of_lt mt) (Nat.le_refl _) start
    have same : label s = label t := congrArg (fun u : g.Vertex => x u) cycle.loop
    exact interval s k (Nat.le_refl _) cycle.left (Nat.le_of_lt cycle.right) (same ▸ last)
  have lower := low k kmem
  rw [atHead] at lower
  have peak := (core_priority ha ⟨lower, bound⟩ (fit (path k))).1
  have atM := fit (path m)
  unfold Tree.Fits at atM
  rw [show H.pos (x (path m)) = .regular a from pos] at atM
  change g.priority (path m) = a.level at atM
  have eqPeak := Nat.le_antisymm peak (atM ▸ cycle.highest m sm mt)
  rw [eqPeak, H.parity ha]

/-- The two call boundaries use this same inequality, once per player.
It prevents even a single owned escape below the side. -/
def Boundary (g : Game n) (p : Bool) (D : Region g) (x : State n l) (cut : Label l) :=
  ∀ v, D v → g.owned v = p → ∀ w : g.Move v, ¬ D w.val → cut ≤ x w.val

/-- No forced visit to an earlier label through the strict prefix, in
the ambient game. Apply once with each player's own boundary. -/
theorem Boundary.no_earlier {floor cut : Label l} (exit : Boundary g p D x cut)
    (tot : Total g D) (lo : ∀ u, D u → floor ≤ x u) (le : floor ≤ cut) (hd : D v) :
    ¬ Reach g p (whole g) (fun u => x u < cut) (fun u => x u < floor) v := by
  intro h
  refine (h.induct (C := fun u => x u < cut ∧ ¬ D u)
    (fun u _ lt => ⟨lt_of_lt_of_le lt le, fun hu => not_le_of_gt lt (lo u hu)⟩) ?_).2 hd
  intro u _ lt hp
  refine ⟨lt, fun hu => ?_⟩
  by_cases own : g.owned u = p
  · obtain ⟨w, _, below, no⟩ := hp.1 own
    exact not_le_of_gt below (exit u hu own w no)
  · obtain ⟨w, hw⟩ := tot u hu
    exact (hp.2 own w trivial).2 hw

/-- Only the part strictly inside the cut needs to pass the restricted tests. -/
structure Window (g : Game n) (p : Bool) (H : Tree l) (D : Region g)
    (a : Node l) (x : State n l) : Prop where
  node : H.Has a
  fits : Compatible g H x
  lower : ∀ v, D v → a.head ≤ x v
  check : ∀ v, D v → x v < a.side → Check g p H D x v

theorem restrict_valid (ha : H.Has a) (valid : Valid g p H x)
    (lo : ∀ v, D v → a.head ≤ x v) (exit : Boundary g p D x a.side) :
    Window g p H D a x := by
  refine ⟨ha, valid.fits, lo, ?_⟩
  intro u hd lt
  have h := valid.check u
  unfold Check at h ⊢
  cases pos : H.pos (x u) <;> simp only [pos] at h ⊢
  · have cut := core_nested ha ⟨lo u hd, lt⟩ pos
    constructor
    · intro own
      obtain ⟨w, _, hw⟩ := h.1 own
      exact ⟨w, Classical.byContradiction fun no =>
        not_le_of_gt (lt_of_lt_of_le hw cut) (exit u hd own w no), hw⟩
    · exact fun own w _ => h.2 own w trivial
  · refine Reach.restrict h (fun _ _ => trivial) ?_ hd
    intro z hz own w _ safe
    have le : x w.val ≤ x u := safe.elim id le_of_lt
    exact Classical.byContradiction fun no =>
      not_le_of_gt (lt_of_le_of_lt le lt) (exit z hz own w no)

theorem Window.stay (h : Window g p H D a x) (tot : Total g D)
    (u) (hd : D u) (lt : x u < a.side) :
    Pre g p D u (fun w => x w < a.side) :=
  (progress_pre tot hd (h.check u hd lt)).map fun _ _ e =>
    progress_cut h.node ⟨h.lower u hd, lt⟩ e

/-- Test the two restricted strategies on one common positional play. -/
theorem incompatible {K : Tree m} {b : Node m} {y : State n m}
    (opp : p ≠ q) (parity : H.odd ≠ K.odd) (tot : Total g D)
    (hx : Window g p H D a x) (hy : Window g q K D b y)
    (hd : D v) (lx : x v < a.side) (ly : y v < b.side) : False := by
  classical
  let both : Region g := fun u => D u ∧ x u < a.side ∧ y u < b.side
  have next (u : g.Vertex) : ∃ w : g.Move u, both u → both w.val ∧
      Progress g p H D x u w.val ∧ Progress g q K D y u w.val := by
    by_cases h : both u
    · obtain ⟨hu, xlt, ylt⟩ := h
      obtain ⟨w, hw, ex, ey⟩ := (progress_pre tot hu (hx.check u hu xlt)).meet
        (progress_pre tot hu (hy.check u hu ylt)) opp
      exact ⟨w, fun _ => ⟨⟨hw, progress_cut hx.node ⟨hx.lower u hu, xlt⟩ ex,
        progress_cut hy.node ⟨hy.lower u hu, ylt⟩ ey⟩, ex, ey⟩⟩
    · exact ⟨(whole_total g u trivial).choose, fun hu => (h hu).elim⟩
  let f : g.Strategy := fun u => (next u).choose
  let path := g.play f f v
  have eq (i : Nat) : path (i+1) = (f (path i)).val := by
    simp [path, Game.play, Game.next]
  have keep (i : Nat) : both (path i) := by
    induction i with
    | zero => exact ⟨hd, lx, ly⟩
    | succ i ih => rw [eq]; exact ((next _).choose_spec ih).1
  have ex (i) : Progress g p H D x (path i) (path (i+1)) := by
    rw [eq]; exact ((next _).choose_spec (keep i)).2.1
  have ey (i) : Progress g q K D y (path i) (path (i+1)) := by
    rw [eq]; exact ((next _).choose_spec (keep i)).2.2
  have winX := progress_wins hx.fits path (fun i => lt_of_lt_of_le (keep i).2.1 (le_top _)) ex
  have winY := progress_wins hy.fits path (fun i => lt_of_lt_of_le (keep i).2.2 (le_top _)) ey
  obtain ⟨i, j, k, cyc, _⟩ := g.play_lasso f f v
  have same := (winX i j k cyc).symm.trans (winY i j k cyc)
  exact parity (by cases h : H.odd <;> cases k : K.odd <;> simp_all)

theorem Valid.strategy (h : Valid g true H x) :
    ∃ f : g.Strategy, ∀ o v, Progress g true H (whole g) x v (g.next f o v).val := by
  classical
  have pre (u) := progress_pre (whole_total g) trivial (h.check u)
  let f : g.Strategy := fun u =>
    if own : g.owned u then ((pre u).1 own).choose else (whole_total g u trivial).choose
  refine ⟨f, fun o u => ?_⟩
  by_cases own : g.owned u
  · simp only [Game.next, f, own, ite_true, dite_true]
    exact ((pre u).1 own).choose_spec.2
  · simp only [Game.next, ite_eq_right own]
    exact (pre u).2 own (o u) trivial

theorem finite_dominion (h : Valid g true H x) :
    Dominion g H.odd (fun v => x v < top l) := by
  obtain ⟨f, good⟩ := h.strategy
  refine ⟨f, fun u hu o => ⟨progress_finite (good o u) hu, ?_⟩⟩
  refine progress_wins h.fits _ ?_ (fun _ => good o _)
  intro i
  induction i with
  | zero => exact hu
  | succ i ih => exact progress_finite (good o _) ih

private theorem swap_pre {S : Region g} (h : Pre g false (whole g) v S) :
    Pre g.swap true (whole g.swap) v S := by
  constructor
  · intro own; exact h.1 (by simpa [Game.swap] using own)
  · intro own; exact h.2 (by simpa [Game.swap] using own)

theorem swap_valid (h : Valid g false H x) : Valid g.swap true H x := by
  refine ⟨h.fits, fun u => ?_⟩
  have ok := h.check u
  unfold Check at ok ⊢
  cases pos : H.pos (x u) <;> simp only [pos] at ok ⊢
  · exact swap_pre ok
  · exact Reach.induct (g := g) ok (C := Down g.swap true (whole g.swap) x (x u))
      (fun _ _ ht => .base trivial ht) (fun _ _ hs hp => .step trivial hs (swap_pre hp))

theorem other_dominion (h : Valid g false H x) :
    Dominion g.swap H.odd (fun v => x v < top l) := finite_dominion (swap_valid h)

end PrefixFloors.AD
