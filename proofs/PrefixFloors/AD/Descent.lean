import PrefixFloors.AD.Updates

namespace PrefixFloors.AD
open Std

/-- A call or an iteration on its current remainder. x and y still label
the entire original game. -/
structure Frame (g : Game n) (l m : Nat) where
  p : Bool
  q : Bool
  H : Tree l
  K : Tree m
  a : Node l
  b : Node m
  D : Region g
  x : State n l
  y : State n m

structure Answer (g : Game n) (l m : Nat) where
  x : State n l
  y : State n m
  sep : Region g

variable {g : Game n} {f : Frame g l m} {c : Node m} {u : g.Vertex}

/-- r is the next higher child head, or the higher side at exhaustion. -/
structure Ready (f : Frame g l m) (r : Nat) : Prop where
  opp : f.p ≠ f.q
  parity : f.H.odd ≠ f.K.odd
  levels : f.b.level = f.a.level + 1
  total : Total g f.D
  left : Band g f.p f.H f.D f.a f.x
  right : Band g f.q f.K f.D f.b f.y
  frontier : ∀ u, f.D u → r ≤ (f.y u).val

theorem Ready.boundaries {r} (h : Ready f r) (hd : f.D u) :
    (¬ Reach g f.p (whole g) (fun w => f.x w < f.a.side) (fun w => f.x w < f.a.head) u) ∧
    (¬ Reach g f.q (whole g) (fun w => f.y w < f.b.side) (fun w => f.y w < f.b.head) u) :=
  ⟨h.left.boundary.no_earlier h.total h.left.lower
    (le_trans (h.left.lower u hd) (h.left.upper u hd)) hd,
   h.right.boundary.no_earlier h.total h.right.lower
    (le_trans (h.right.lower u hd) (h.right.upper u hd)) hd⟩

structure Entry (f : Frame g l m) : Prop extends Ready f (f.b.tail.val+1) where
  strict : ∀ u, f.D u → f.x u < f.a.side

/-- The separator need not certify wins. Each rejected side has reached
the cut in the actual returned labels. -/
structure Post (f : Frame g l m) (z : Answer g l m) : Prop where
  sub : ∀ u, z.sep u → f.D u
  left : Change g f.p f.H f.D f.a f.x z.x
  right : Change g f.q f.K f.D f.b f.y z.y
  outside : ∀ u, f.D u → ¬ z.sep u → z.x u = f.a.side
  inside : ∀ u, z.sep u → z.y u = f.b.side

namespace Frame

def highest (f : Frame g l m) : Region g := fun u => g.priority u = f.a.level
abbrev topAttr (f : Frame g l m) := Attr g f.p f.D f.highest

noncomputable def lowerMove (f : Frame g l m) :=
  move g f.H f.D f.x f.a.tail f.topAttr

/-- Max with the side leaves labels already at or past it unchanged. -/
noncomputable def transfer (f : Frame g l m) (c : Node m) :=
  raise g f.topAttr f.y c.side

def outsideChild (f : Frame g l m) (c : Node m) : Region g :=
  fun u => ¬ c.Core (f.transfer c u)

abbrev escaping (f : Frame g l m) (c : Node m) :=
  Attr g f.p f.D (f.outsideChild c)

noncomputable def child (f : Frame g l m) (c : Node m) : Frame g m l :=
  ⟨f.q, f.p, f.K, f.H, c, f.a, Rest g f.p f.D (f.outsideChild c),
    raise g (f.escaping c) (f.transfer c) c.side, f.lowerMove⟩

end Frame

structure Descent (f : Frame g l m) (c : Node m) : Prop where
  left : Change g f.p f.H f.D f.a f.x (f.child c).y
  right : Change g f.q f.K f.D f.b f.y (f.child c).x
  trap : Trap g f.p f.D (f.child c).D
  entry : Entry (f.child c)
  excluded : ∀ u, f.D u → ¬ (f.child c).D u → c.side ≤ (f.child c).x u

theorem Descent.corrected_entry (h : Descent f c) :
    (f.child c).D u ↔ f.D u ∧ c.Core ((f.child c).x u) ∧
      (f.a.Core ((f.child c).y u) ∨ (f.child c).y u = f.a.side) := by
  constructor
  · intro hu
    refine ⟨h.trap.sub u hu, ⟨h.entry.left.lower _ hu, h.entry.strict _ hu⟩, ?_⟩
    by_cases eq : (f.child c).y u = f.a.side
    · exact .inr eq
    · exact .inl ⟨h.entry.right.lower _ hu, lt_of_le_of_ne (h.entry.right.upper _ hu) eq⟩
  · rintro ⟨hd, mem, _⟩
    exact Classical.byContradiction fun no => not_le_of_gt mem.2 (h.excluded u hd no)

theorem tail_target {p : Bool} {H : Tree l} {D : Region g} {a : Node l}
    {x : State n l} (b : Band g p H D a x) (hd : D u) (lt : x u < a.tail) :
    g.priority u = a.level := by
  have eq : x u = a.head := by
    apply le_antisymm _ (b.lower u hd)
    change (x u).val < a.tail.val at lt
    rw [a.next] at lt
    exact Nat.le_of_lt_succ lt
  exact (core_priority b.node ⟨b.lower u hd, lt_trans lt a.room⟩ (b.fits u)).2.mpr eq

theorem lower_move {r} (h : Ready f r) :
    Change g f.p f.H f.D f.a f.x f.lowerMove := by
  apply h.left.move (f.H.atTail h.left.node) f.a.room
  intro u hd lt
  exact tail_target h.left hd (lt_of_le_of_lt (h.left.below _) lt)

theorem top_transfer (h : Ready f c.head.val) (hc : f.K.Has c)
    (level : c.level + 2 = f.b.level) (lt : c.side < f.b.side) :
    Change g f.q f.K f.D f.b f.y (f.transfer c) := by
  have win := h.right.windowAt hc (le_of_lt lt) h.frontier
  apply h.right.set hc (le_of_lt lt) h.frontier (fun _ hu => hu.domain)
  intro v hv
  refine win.exclude_attr h.opp h.total ?_ hv
  intro u hd ht
  apply Std.not_lt.mp
  intro below
  have bound := (core_priority hc ⟨win.lower u hd, below⟩ (win.fits u)).1
  change g.priority u = f.a.level at ht
  have := h.levels
  omega

/-- Lift the restricted escape strategy to the original arena. At an
omitted Q move the Q boundary itself supplies the target. -/
theorem ambient_escape (h : Ready f c.head.val) (hc : f.K.Has c)
    (level : c.level + 2 = f.b.level) (lt : c.side < f.b.side)
    (esc : f.escaping c u) :
    Reach g f.p (whole g) (fun v => f.escaping c v ∧ c.Core (f.transfer c v))
      (fun v => c.side ≤ f.transfer c v) u := by
  have my := top_transfer h hc level lt
  have y := h.right.after my
  have lo (v) (hd : f.D v) : c.head ≤ f.transfer c v :=
    le_trans (show c.head ≤ f.y v from h.frontier v hd) (my.inc v)
  let R := Reach g f.p (whole g) (fun v => f.escaping c v ∧ c.Core (f.transfer c v))
    (fun v => c.side ≤ f.transfer c v)
  refine (Reach.induct esc (C := fun v => f.escaping c v ∧ R v) ?_ ?_).2
  · intro v hd bad
    exact ⟨.base hd bad, .base trivial (Std.not_lt.mp fun below => bad ⟨lo _ hd, below⟩)⟩
  · intro v hd _ pre
    have here : f.escaping c v := .step hd hd (pre.map fun _ _ hw => hw.1)
    refine ⟨here, ?_⟩
    by_cases below : f.transfer c v < c.side
    · refine Reach.step trivial ⟨here, lo v hd, below⟩ ⟨?_, ?_⟩
      · intro own
        obtain ⟨w, _, _, hw⟩ := pre.1 own
        exact ⟨w, trivial, hw⟩
      · intro no w _
        by_cases inside : f.D w.val
        · exact (pre.2 no w inside).2
        · exact .base trivial (le_trans (le_of_lt lt)
            (y.boundary v hd (other_owner no h.opp) w inside))
    · exact .base trivial (Std.not_lt.mp below)

/-- Stale vertices can be attracted to the complement only outside the
global least c-core. The remaining core is the whole complement of B. -/
theorem repair (h : Ready f c.head.val) (hc : f.K.Has c)
    (level : c.level + 2 = f.b.level) (lt : c.side < f.b.side) : Descent f c := by
  have mx := lower_move h
  have my := top_transfer h hc level lt
  have y := h.right.after my
  have lo (v) (hd : f.D v) : c.head ≤ f.transfer c v :=
    le_trans (show c.head ≤ f.y v from h.frontier v hd) (my.inc v)
  have cut := le_of_lt lt
  have win := y.windowAt hc cut lo
  have target (v) (hd : f.D v) (bad : f.outsideChild c v) :
      c.side ≤ cold g f.q f.K v :=
    le_trans (Std.not_lt.mp fun below => bad ⟨lo v hd, below⟩) (my.below _)
  have escape (v) (hv : f.escaping c v) : c.side ≤ cold g f.q f.K v :=
    win.exclude_attr h.opp h.total target hv
  have update := y.set hc cut lo (fun _ hu => hu.domain) escape
  have right := my.trans update
  have trap : Trap g f.p f.D (f.child c).D := rest_trap h.total f.p (f.outsideChild c)
  have inside (v) (hv : (f.child c).D v) : c.Core ((f.child c).x v) := by
    have no : ¬ f.escaping c v := hv.2
    have eq : (f.child c).x v = f.transfer c v := raise_off no
    rw [eq]
    exact Classical.byContradiction fun out => no (.base hv.1 out)
  have excluded (v) (hd : f.D v) (out : ¬ (f.child c).D v) : c.side ≤ (f.child c).x v := by
    have yes : f.escaping c v := Classical.byContradiction fun no => out ⟨hd, no⟩
    change c.side ≤ raise g (f.escaping c) (f.transfer c) c.side v
    rw [raise_on yes]
    exact right_le_max
  have b := (h.right.after right).restrict hc cut trap.sub
    (fun v hv => ⟨(inside v hv).1, le_of_lt (inside v hv).2⟩) excluded
  have a := (h.left.after mx).trap trap
  refine ⟨mx, right, trap, ⟨⟨Ne.symm h.opp, Ne.symm h.parity, ?_, trap.total,
    b, a, ?_⟩, fun v hv => (inside v hv).2⟩, excluded⟩
  · change f.a.level = c.level + 1
    have := h.levels
    omega
  · intro v hv
    have away : ¬ f.topAttr v := by
      intro yes
      have past : c.side ≤ f.transfer c v := by
        unfold Frame.transfer
        rw [raise_on yes]
        exact right_le_max
      exact hv.2 (.base hv.1 (fun mem => not_le_of_gt mem.2 past))
    have tail : f.a.tail ≤ f.x v :=
      Std.not_lt.mp fun earlier => away (.base hv.1 (tail_target h.left hv.1 earlier))
    exact move_past hv.1 away tail (lt_of_lt_of_le f.a.room (le_top _))

end PrefixFloors.AD
