import PrefixFloors.AD.Cut

namespace PrefixFloors.AD
open Std

variable {g : Game n} {p q : Bool} {D E T : Region g} {H : Tree l}
  {a c : Node l} {x y z : State n l} {i : Label l} {v : g.Vertex}

structure Safe (g : Game n) (p : Bool) (H : Tree l) (x : State n l) : Prop where
  fits : Compatible g H x
  below : Below x (cold g p H)

/-- The upper endpoint is included during the loop, for either player. -/
structure Band (g : Game n) (p : Bool) (H : Tree l) (D : Region g)
    (a : Node l) (x : State n l) : Prop extends Safe g p H x where
  node : H.Has a
  lower : ∀ v, D v → a.head ≤ x v
  upper : ∀ v, D v → x v ≤ a.side
  boundary : Boundary g p D x a.side

/-- Effect on the entire active game, including the suspended caller. -/
structure Change (g : Game n) (p : Bool) (H : Tree l) (D : Region g)
    (a : Node l) (x y : State n l) : Prop extends Safe g p H y where
  inc : Below x y
  off : ∀ v, ¬ D v → y v = x v
  cap : ∀ v, D v → y v ≤ a.side

theorem Band.id (b : Band g p H D a x) : Change g p H D a x x :=
  ⟨b.toSafe, fun _ => le_refl _, fun _ _ => rfl, b.upper⟩

theorem Change.then_sub (h : Change g p H D a x y) (k : Change g p H E c y z)
    (sub : ∀ u, E u → D u) (cut : c.side ≤ a.side) : Change g p H D a x z := by
  refine ⟨k.toSafe, fun u => le_trans (h.inc u) (k.inc u), fun u hu =>
    (k.off u (fun he => hu (sub u he))).trans (h.off u hu), ?_⟩
  intro u hd
  by_cases he : E u
  · exact le_trans (k.cap u he) cut
  · rw [k.off u he]; exact h.cap u hd

theorem Change.trans (h : Change g p H D a x y) (k : Change g p H D a y z) :
    Change g p H D a x z := h.then_sub k (fun _ hu => hu) (le_refl _)

theorem Band.after (b : Band g p H D a x) (h : Change g p H D a x y) :
    Band g p H D a y :=
  ⟨h.toSafe, b.node, fun u hd => le_trans (b.lower u hd) (h.inc u), h.cap,
    fun u hd own w out => le_trans (b.boundary u hd own w out) (h.inc _)⟩

theorem Band.trap (b : Band g p H D a x) (t : Trap g p D E) : Band g p H E a x :=
  ⟨b.toSafe, b.node, fun u hu => b.lower u (t.sub _ hu), fun u hu => b.upper u (t.sub _ hu),
    fun u hu own w out => b.boundary u (t.sub _ hu) own w
      (fun hw => out (t.closed u hu own w hw))⟩

theorem Band.restrict (b : Band g p H D a x) (hc : H.Has c) (cut : c.side ≤ a.side)
    (sub : ∀ u, E u → D u) (inside : ∀ u, E u → c.head ≤ x u ∧ x u ≤ c.side)
    (outside : ∀ u, D u → ¬ E u → c.side ≤ x u) : Band g p H E c x := by
  refine ⟨b.toSafe, hc, fun u hu => (inside u hu).1, fun u hu => (inside u hu).2, ?_⟩
  intro u hu own w out
  by_cases hd : D w.val
  · exact outside _ hd out
  · exact le_trans cut (b.boundary u (sub _ hu) own w hd)

/-- Restrict the global least labelling, without recomputing a local least one. -/
theorem Band.windowAt (b : Band g p H D a x) (hc : H.Has c) (cut : c.side ≤ a.side)
    (lo : ∀ u, D u → c.head ≤ x u) : Window g p H D c (cold g p H) :=
  restrict_valid hc (completion_valid ..) (fun u hu => le_trans (lo u hu) (b.below _))
    (fun u hu own w out => le_trans cut (le_trans (b.boundary u hu own w out) (b.below _)))

theorem Band.window (b : Band g p H D a x) : Window g p H D a (cold g p H) :=
  b.windowAt b.node (le_refl _) b.lower

theorem Window.exclude_attr (h : Window g p H D a x) (opp : q ≠ p) (tot : Total g D)
    (targets : ∀ u, D u → T u → a.side ≤ x u) (hv : Attr g q D T v) :
    a.side ≤ x v :=
  Std.not_lt.mp (attr_avoids opp (h.stay tot)
    (fun u hd ht => not_lt_of_ge (targets u hd ht)) hv)

theorem Band.set (b : Band g p H D a x) (hc : H.Has c) (cut : c.side ≤ a.side)
    (lo : ∀ u, D u → c.head ≤ x u) (sub : ∀ u, E u → D u)
    (bound : ∀ u, E u → c.side ≤ cold g p H u) :
    Change g p H D a x (raise g E x c.side) := by
  refine ⟨⟨?_, raise_below b.below bound⟩, raise_ge _ _ _ _,
    fun _ out => raise_off fun hu => out (sub _ hu), ?_⟩
  · intro u
    by_cases he : E u
    · rw [raise_on he]
      by_cases lt : x u < c.side
      · rw [max_eq_ite, ite_eq_right (not_le_of_gt lt)]
        have fit := core_priority hc ⟨lo u (sub u he), lt⟩ (b.fits u)
        exact side_fits hc (Nat.le_succ_of_le fit.1)
      · rw [max_eq_ite, ite_eq_left (Std.not_lt.mp lt)]
        exact b.fits u
    · rw [raise_off he]; exact b.fits u
  · intro u hd
    by_cases he : E u
    · rw [raise_on he]; exact max_le_iff.mpr ⟨b.upper u hd, cut⟩
    · rw [raise_off he]; exact b.upper u hd

/-- Restricted is_ad requires all vertices strictly inside the given core. -/
def IsAD (g : Game n) (p : Bool) (H : Tree l) (D : Region g) (a : Node l) (x : State n l) :=
  ∀ u, D u → a.Core (x u) ∧ Check g p H D x u

theorem winning_set {K : Tree m} {b : Node m} {y : State n m}
    (left : Band g p H D a x) (right : Band g q K D b y)
    (opp : p ≠ q) (parity : H.odd ≠ K.odd) (tot : Total g D)
    (yes : IsAD g p H D a x) : Change g q K D b y (raise g D y b.side) := by
  have good : Window g p H D a x :=
    ⟨left.node, left.fits, left.lower, fun u hd _ => (yes u hd).2⟩
  apply right.set right.node (le_refl _) right.lower (fun _ h => h)
  exact fun u hu => Std.not_lt.mp fun lt =>
    incompatible opp parity tot good right.window hu (yes u hu).1.2 lt

/-- Move a single lazy fibre outside the indicated attractor. -/
noncomputable def move (g : Game n) (H : Tree l) (D : Region g) (x : State n l)
    (i : Label l) (keep : Region g) : State n l := by
  classical
  exact fun v => if h : g.active v then
      if D ⟨v,h⟩ ∧ x v = i ∧ ¬ keep ⟨v,h⟩ then first H (g.priority v) (i.val+1) else x v
    else x v

theorem move_past (h : D v) (no : ¬ T v) (le : i ≤ x v) (lt : i < top l) :
    i < move g H D x i T v := by
  by_cases eq : x v = i
  · simp only [move, v.property, dite_true, h, eq, no, not_false_eq_true, and_self, ite_true]
    exact first_ge _ _ lt
  · simpa [move, v.property, eq] using lt_of_le_of_ne le (Ne.symm eq)

/-- At the unchanged lazy threshold the global witness would reach the
target inside D. This works for the tail and for the returning child side. -/
theorem Band.move {d} (b : Band g p H D a x) (lazy : H.pos i = .lazy d)
    (cut : i < a.side) (targets : ∀ u, D u → cold g p H u < i → T u) :
    Change g p H D a x (AD.move g H D x i (Attr g p D T)) := by
  classical
  let A := cold g p H
  let keep := Attr g p D T
  have strict (u) (hd : D u) (eq : x u = i) (no : ¬ keep u) : i < A u := by
    have le : i ≤ A u := eq ▸ b.below u
    apply lt_of_le_of_ne le
    intro same
    have h := b.window.check u hd (lt_of_eq_of_lt same.symm cut)
    have atI : cold g p H u = i := same.symm
    unfold Check at h
    simp only [atI, lazy] at h
    apply no
    exact Reach.induct h (C := keep)
      (fun w hw lt => .base hw (targets w hw lt)) (fun _ hw _ hp => .step hw hw hp)
  have change (u : g.Vertex) : AD.move g H D x i keep u = x u ∨
      (x u = i ∧ i < A u ∧ AD.move g H D x i keep u = first H (g.priority u) (i.val+1)) := by
    simp only [AD.move, u.property, dite_true]
    split
    next h => exact .inr ⟨h.2.1, strict u h.1 h.2.1 h.2.2, rfl⟩
    · exact .inl rfl
  refine ⟨⟨?_, ?_⟩, ?_, ?_, ?_⟩
  · intro u
    rcases change u with eq | ⟨_, _, eq⟩ <;> rw [eq]
    · exact b.fits u
    · exact first_fits ..
  · intro u
    by_cases hu : g.active u
    · let w : g.Vertex := ⟨u, hu⟩
      rcases change w with eq | ⟨_, lt, eq⟩
      · exact le_trans (le_of_eq eq) (b.below u)
      · exact le_trans (le_of_eq eq) (first_le lt (b.window.fits w))
    · simpa only [AD.move, dite_eq_right hu] using b.below u
  · intro u
    by_cases hu : g.active u
    · let w : g.Vertex := ⟨u, hu⟩
      rcases change w with eq | ⟨same, _, eq⟩
      · exact le_of_eq eq.symm
      · have ge : i < first H (g.priority w) (i.val+1) :=
          first_ge _ _ (lt_of_lt_of_le cut (le_top _))
        exact le_trans (le_of_eq same) (le_trans (le_of_lt ge) (le_of_eq eq.symm))
    · simp [AD.move, hu]
  · intro u hu; simp [AD.move, u.property, hu]
  · intro u hd
    rcases change u with eq | ⟨same, _, eq⟩
    · exact le_trans (le_of_eq eq) (b.upper u hd)
    · have h := core_priority b.node ⟨b.lower u hd, lt_of_eq_of_lt same cut⟩ (b.fits u)
      exact le_trans (le_of_eq eq) (first_le cut (side_fits b.node (Nat.le_succ_of_le h.1)))

/-- The three branches of assign at the next child or sibling. -/
def assign (a : Node l) (d : Nat) :=
  if d = a.level then a.head else if d < a.level then a.tail else a.side

theorem assign_first (ha : H.Has a) {d} (le : d ≤ a.level + 1) :
    assign a d = first H d a.head.val := by
  let j := first H d a.head.val
  have lower : a.head ≤ j := first_ge H d (le_top _)
  have fit : H.Fits j d := first_fits ..
  have ht : a.head < a.tail := Nat.le_of_eq a.next.symm
  have least (k : Label l) (left : a.head ≤ k) (ok : H.Fits k d) : j ≤ k := first_le left ok
  unfold assign
  split
  next eq =>
    exact le_antisymm lower (least _ (le_refl _) (by unfold Tree.Fits; rw [ha]; exact eq))
  next ne =>
    split
    next lt =>
      have diff : a.head ≠ j := by
        intro eq
        unfold Tree.Fits at fit
        rw [← eq, ha] at fit
        exact ne fit
      have lo : a.tail.val ≤ j.val := by rw [a.next]; exact lt_of_le_of_ne lower diff
      exact le_antisymm lo (least _ (le_of_lt ht) (by unfold Tree.Fits; rw [H.atTail ha]; exact lt))
    next ge =>
      refine le_antisymm (Std.not_lt.mp ?_) (least _ (le_of_lt (lt_trans ht a.room)) (side_fits ha le))
      intro lt
      have bound := (core_priority ha ⟨lower, lt⟩ fit).1
      exact ne (Nat.le_antisymm bound (Nat.le_of_not_lt ge))

theorem move_destination (ha : H.Has a) {d : Nat} {cs : List (Node l)} {start : Nat}
    (blocks : Blocks H.pos a.level a.side.val start cs) (lt : d < a.level) :
    first H d start = match cs with
      | [] => a.side
      | c :: _ => assign c d := by
  cases blocks with
  | nil =>
    have fit := side_fits ha (q := d) (by omega)
    exact le_antisymm (first_le (Nat.le_refl _) fit) (first_ge H d (le_top _))
  | cons hc lev _ => exact (assign_first hc (d := d) (by omega)).symm

end PrefixFloors.AD
