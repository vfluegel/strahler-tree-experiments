import PrefixFloors.AD.Strategy

namespace PrefixFloors.AD
open Std

variable {g : Game n} {p : Bool} {D T : Region g} {H : Tree l}
  {a : Node l} {x : State n l} {v : g.Vertex} {i stop : Label l} {r d : Nat}

structure Least (g : Game n) (p : Bool) (H : Tree l) (x : State n l) : Prop
    extends Valid g p H x where
  minimal : ∀ y, Valid g p H y → Below x y

theorem cold_least_valid (g : Game n) (p : Bool) (H : Tree l) :
    Least g p H (cold g p H) :=
  ⟨completion_valid .., fun _ => cold_least⟩

/-- If the one/all test reaches the prefix through a lazy position,
leastness already puts the source in that prefix. -/
theorem lazy_closed (least : Least g p H x) (lazy : H.pos i = .lazy d)
    (fit : H.Fits i (g.priority v))
    (pre : Pre g p (whole g) v (fun w => x w ≤ i)) : x v ≤ i := by
  apply Std.not_lt.mp
  intro lt
  let y : State n l := fun u => if u = v.val then i else x u
  have eq : y v = i := by simp [y]
  have le : Below y x := by
    intro u
    by_cases h : u = v.val
    · subst u; rw [eq]; exact le_of_lt lt
    · simp [y, h]
  have down : Down g p (whole g) y i v := by
    refine Reach.step trivial (le_of_eq eq) (pre.map ?_)
    intro w _ hw
    by_cases same : x w = i
    · have h := least.check w
      simp only [Check, same, lazy] at h
      exact Reach.mono h (fun u hu => le_trans (le u) hu)
        (fun u hu => lt_of_le_of_lt (le u) hu)
    · exact .base trivial (lt_of_le_of_lt (le w) (lt_of_le_of_ne hw same))
  have valid : Valid g p H y := by
    constructor
    · intro u
      by_cases h : u = v
      · subst u; rw [eq]; exact fit
      · have ne : u.val ≠ v.val := fun e => h (Subtype.ext e)
        simpa only [y, ite_eq_right ne] using least.fits u
    · intro u
      by_cases h : u = v
      · subst u; simp only [Check, eq, lazy]; exact down
      · exact check_lower le (ite_eq_right (fun e => h (Subtype.ext e))) (least.check u)
  exact not_le_of_gt lt (eq ▸ least.minimal y valid v)

def segment (g : Game n) (x : State n l) (r : Nat) (stop : Label l) : Region g :=
  fun u => r ≤ (x u).val ∧ x u < stop

abbrev core (g : Game n) (x : State n l) (a : Node l) := segment g x a.head.val a.side

/-- A remainder after removal of earlier attractors. Player moves cannot
go back to them. Opponent moves cannot go above the enclosing core. -/
structure Slice (g : Game n) (p : Bool) (x : State n l) (r : Nat) (stop : Label l) : Prop where
  total : Total g (segment g x r stop)
  lower : ∀ u, segment g x r stop u → g.owned u = p → ∀ w : g.Move u, r ≤ (x w.val).val
  upper : ∀ u, segment g x r stop u → g.owned u ≠ p → ∀ w : g.Move u, x w.val < stop

private theorem global_stay (valid : Valid g p H x) (ha : H.Has a) (hv : core g x a v) :
    Pre g p (whole g) v (fun w => x w < a.side) :=
  (progress_pre (whole_total g) trivial (valid.check v)).map fun _ _ e =>
    progress_cut ha hv e

theorem slice_core (valid : Valid g p H x) (ha : H.Has a)
    (sub : ∀ u, core g x a u → D u) (tot : Total g D)
    (lower : ∀ u, core g x a u → g.owned u = p → ∀ w : g.Move u, a.head ≤ x w.val)
    (floor : ∀ u, D u → a.head ≤ x u) :
    Slice g p x a.head.val a.side ∧ Trap g (!p) D (core g x a) := by
  have roof (u) (hu : core g x a u) (no : g.owned u ≠ p) (w : g.Move u) :=
    (global_stay valid ha hu).2 no w trivial
  have total : Total g (core g x a) := by
    intro u hu
    by_cases own : g.owned u = p
    · obtain ⟨w, _, hw⟩ := (global_stay valid ha hu).1 own
      exact ⟨w, lower u hu own w, hw⟩
    · obtain ⟨w, hw⟩ := tot u (sub u hu)
      exact ⟨w, floor _ hw, roof u hu own w⟩
  refine ⟨⟨total, lower, roof⟩, sub, total, fun u hu own w hw => ⟨floor _ hw, ?_⟩⟩
  exact roof u hu (by rw [own]; cases p <;> decide) w

private theorem after_block {r : Nat} (lo : r ≤ i.val)
    (attr : ∀ u, Attr g p (segment g x r stop) T u ↔ r ≤ (x u).val ∧ x u ≤ i) :
    Rest g p (segment g x r stop) T = segment g x (i.val+1) stop := by
  funext u
  apply propext
  change (_ ∧ _) ∧ ¬ Attr g p _ T u ↔ _ ∧ _
  rw [attr]
  constructor
  · rintro ⟨⟨f, h⟩, no⟩
    exact ⟨show i < x u from Std.not_le.mp (fun le => no ⟨f, le⟩), h⟩
  · rintro ⟨lft, rt⟩
    exact ⟨⟨Nat.le_trans lo (Nat.le_of_succ_le lft), rt⟩, fun h => not_le_of_gt lft h.2⟩

/-- One step covers both H+T and a child core plus its side. -/
theorem exact_attractor (least : Least g p H x) (sl : Slice g p x r stop)
    (lazy : H.pos i = .lazy d) (lo : r ≤ i.val) (hi : i < stop)
    (target : ∀ u, segment g x r stop u → (T u ↔ x u < i))
    (accept : ∀ u, segment g x r stop u → i < x u → H.Fits i (g.priority u)) :
    (∀ u, Attr g p (segment g x r stop) T u ↔ r ≤ (x u).val ∧ x u ≤ i) ∧
    Slice g p x (i.val+1) stop := by
  let R := segment g x r stop
  have exactSet (u) : Attr g p R T u ↔ r ≤ (x u).val ∧ x u ≤ i := by
    constructor
    · intro h
      refine ⟨h.domain.1, Reach.induct h (C := fun z => x z ≤ i)
        (fun z hz ht => le_of_lt ((target z hz).mp ht)) ?_⟩
      intro z hz _ pre
      apply Std.not_lt.mp
      intro lt
      apply not_le_of_gt lt
      apply lazy_closed least lazy (accept z hz lt)
      constructor
      · intro own
        obtain ⟨w, _, hw⟩ := pre.1 own
        exact ⟨w, trivial, hw⟩
      · intro no w _
        by_cases f : r ≤ (x w.val).val
        · exact pre.2 no w ⟨f, sl.upper z hz no w⟩
        · exact Nat.le_trans (Nat.le_of_lt (Nat.lt_of_not_ge f)) lo
    · rintro ⟨left, right⟩
      have hu : R u := ⟨left, lt_of_le_of_lt right hi⟩
      by_cases eq : x u = i
      · have h := least.check u
        simp only [Check, eq, lazy] at h
        have reach : Down g p R x i u := by
          refine Reach.restrict h (fun _ _ => trivial) ?_ hu
          intro z hz own w _ safe
          exact ⟨sl.lower z hz own w, lt_of_le_of_lt (safe.elim id le_of_lt) hi⟩
        exact Reach.induct reach (C := Attr g p R T)
          (fun z hz ht => .base hz ((target z hz).mpr ht)) (fun _ hz _ hp => .step hz hz hp)
      · exact .base hu ((target u hu).mpr (lt_of_le_of_ne right eq))
  have trap := rest_trap sl.total p T
  rw [after_block lo exactSet] at trap
  refine ⟨exactSet, trap.total, ?_, fun u hu => sl.upper u (trap.sub u hu)⟩
  intro u hu own w
  have f := sl.lower u (trap.sub u hu) own w
  by_cases lt : x w.val < stop
  · exact (trap.closed u hu own w ⟨f, lt⟩).1
  · exact show i < x w.val from lt_of_lt_of_le hi (Std.not_lt.mp lt)

/- The stored sets, in host order. Empty child blocks can be skipped.
The last premise of each forest step uses the actual attractor complement. -/
mutual
  inductive Decomposition (g : Game n) (p : Bool) (H : Tree l) (x : State n l) :
      Node l → Prop
    | node {a : Node l} : H.Has a → Total g (core g x a) →
        (∀ u, core g x a u → g.priority u ≤ a.level ∧ (g.priority u = a.level ↔ x u = a.head)) →
        (∀ u, Attr g p (core g x a) (fun v => g.priority v = a.level) u ↔
          a.head ≤ x u ∧ x u ≤ a.tail) →
        Forest g p H x a (H.children a)
          (Rest g p (core g x a) (fun v => g.priority v = a.level)) →
        Decomposition g p H x a

  inductive Forest (g : Game n) (p : Bool) (H : Tree l) (x : State n l) :
      Node l → List (Node l) → Region g → Prop
    | nil {a : Node l} {D : Region g} : (∀ u, ¬ D u) → Forest g p H x a [] D
    | cons {a c : Node l} {cs : List (Node l)} {D : Region g} : c.level + 2 = a.level →
        Trap g (!p) D (core g x c) →
        (∀ u, Attr g p D (core g x c) u ↔ c.head ≤ x u ∧ x u ≤ c.side) →
        (∀ u : g.Vertex, x u = c.side → ∃ w, core g x c w) →
        Decomposition g p H x c →
        Forest g p H x a cs (Rest g p D (core g x c)) →
        Forest g p H x a (c :: cs) D
end

private theorem target_nonempty (tot : Total g D) (h : Attr g p D T v) : ∃ w, T w := by
  refine Reach.induct h (C := fun _ => ∃ w, T w) (fun u _ hu => ⟨u, hu⟩) ?_
  intro u hd _ hp
  by_cases own : g.owned u = p
  · obtain ⟨_, _, ht⟩ := hp.1 own
    exact ht
  · obtain ⟨w, hw⟩ := tot u hd
    exact hp.2 own w hw

private theorem forest_of_blocks {cs : List (Node l)} (least : Least g p H x)
    (ha : H.Has a) (blocks : Blocks H.pos a.level a.side.val r cs)
    (start : a.head.val < r) (sl : Slice g p x r a.side)
    (child : ∀ c, H.Has c → c.level < a.level → Slice g p x c.head.val c.side →
      Decomposition g p H x c) :
    Forest g p H x a cs (segment g x r a.side) := by
  induction blocks with
  | nil => exact .nil (fun _ h => not_le_of_gt h.2 h.1)
  | @cons c cs hc lev rest ih =>
    have lt : c.side < a.side := rest.bound
    have low : c.head.val ≤ c.side.val :=
      Nat.le_trans (Nat.le_succ _) (c.next ▸ le_of_lt c.room : c.head.val + 1 ≤ c.side.val)
    have sub (u) (hu : core g x c u) : segment g x c.head.val a.side u :=
      ⟨hu.1, lt_trans hu.2 lt⟩
    obtain ⟨sc, trap⟩ := slice_core least.toValid hc sub sl.total
      (fun u hu => sl.lower u (sub u hu)) (fun _ hu => hu.1)
    have pos := H.atSide hc (lt_of_lt_of_le lt (le_top _))
    have fit (u) (hu : segment g x c.head.val a.side u) (_ : c.side < x u) :
        H.Fits c.side (g.priority u) := by
      unfold Tree.Fits
      rw [pos, lev]
      exact (inside ha (i := x u) (Nat.lt_of_lt_of_le start hu.1) hu.2).1 _ (least.fits u)
    obtain ⟨attr, next⟩ := exact_attractor (T := core g x c) least sl pos low lt
      (fun _ hu => ⟨And.right, fun h => ⟨hu.1, h⟩⟩) fit
    refine .cons lev trap attr ?_ (child c hc (by omega) sc) ?_
    · intro u eq
      exact target_nonempty sl.total ((attr u).mpr (by rw [eq]; exact ⟨low, le_refl _⟩))
    · rw [after_block low attr]
      exact ih (by omega) next

theorem materialize_node {a : Node l} (least : Least g p H x) (ha : H.Has a)
    (sl : Slice g p x a.head.val a.side) : Decomposition g p H x a := by
  have priority (u) (hu : core g x a u) := core_priority ha hu (least.fits u)
  have target (u) (hu : core g x a u) : g.priority u = a.level ↔ x u < a.tail := by
    rw [(priority u hu).2]
    have left := hu.1
    rw [Fin.ext_iff]
    change (x u).val = a.head.val ↔ (x u).val < a.tail.val
    rw [a.next]
    exact ⟨fun h => h ▸ Nat.lt_succ_self _, fun h => Nat.le_antisymm (Nat.le_of_lt_succ h) left⟩
  have fit (u) (hu : core g x a u) (lt : a.tail < x u) : H.Fits a.tail (g.priority u) := by
    unfold Tree.Fits
    rw [H.atTail ha]
    have ht : a.head < a.tail := Nat.le_of_eq a.next.symm
    exact (inside ha (lt_trans ht lt) hu.2).1 _ (least.fits u)
  have lo : a.head.val ≤ a.tail.val := by rw [a.next]; omega
  obtain ⟨attr, next⟩ := exact_attractor (T := fun u => g.priority u = a.level)
    least sl (H.atTail ha) lo a.room target fit
  refine .node ha sl.total priority attr ?_
  rw [after_block lo attr]
  apply forest_of_blocks least ha (H.layout ha) (by omega) next
  intro c hc lt sc
  exact materialize_node least hc sc
termination_by a.level

theorem materialize (g : Game n) (p : Bool) (H : Tree l) :
    Decomposition g p H (cold g p H) H.root ∧
    (∀ v, core g (cold g p H) H.root v ↔ cold g p H v < top l) := by
  have least := cold_least_valid g p H
  have floor (u : g.Vertex) : H.root.head ≤ cold g p H u := by
    rw [H.start]; exact Nat.zero_le _
  have sl := slice_core least.toValid H.atRoot (fun _ _ => trivial) (whole_total g)
    (fun _ _ _ _ => floor _) (fun _ _ => floor _)
  refine ⟨materialize_node least H.atRoot sl.1, fun u => ?_⟩
  rw [← H.finish]
  exact ⟨And.right, fun h => ⟨floor u, h⟩⟩

/- Conversely read a classical decomposition encoded by these fibres.
Only the root trap and the removal rules are needed, without leastness. -/

private def Roof (g : Game n) (p : Bool) (x : State n l) (a : Node l) :=
  ∀ u, core g x a u → g.owned u ≠ p → ∀ w : g.Move u, x w.val < a.side

private def ChecksOn (g : Game n) (p : Bool) (H : Tree l) (x : State n l) (D : Region g) :=
  ∀ u, D u → H.Fits (x u) (g.priority u) ∧ Check g p H (whole g) x u

private theorem read_lazy (roof : Roof g p x a) (start : a.head.val ≤ r)
    (lo : r ≤ i.val) (pos : H.pos i = .lazy d)
    (target : ∀ u, segment g x r a.side u → T u → x u < i)
    (attr : ∀ u, Attr g p (segment g x r a.side) T u ↔ r ≤ (x u).val ∧ x u ≤ i)
    (eq : x v = i) : Check g p H (whole g) x v := by
  have hit := (attr v).mpr (by rw [eq]; exact ⟨lo, le_refl _⟩)
  have exit (u) (hu : segment g x r a.side u) (no : g.owned u ≠ p) (w : g.Move u)
      (out : ¬ segment g x r a.side w.val) : x w.val < i := by
    have lt := roof u ⟨Nat.le_trans start hu.1, hu.2⟩ no w
    exact Nat.lt_of_lt_of_le (Nat.lt_of_not_ge (fun h => out ⟨h, lt⟩)) lo
  simp only [Check, eq, pos]
  exact (ambient_reach (U := fun z => x z < i) target exit hit).mono
    (fun z hz => ((attr z).mp hz.1).2) (fun _ hz => hz)

private theorem read_forest {cs : List (Node l)} (roof : Roof g p x a)
    (prio : ∀ u, core g x a u → g.priority u ≤ a.level ∧ (g.priority u = a.level ↔ x u = a.head))
    (blocks : Blocks H.pos a.level a.side.val r cs) (start : a.head.val < r)
    (forest : Forest g p H x a cs (segment g x r a.side))
    (child : ∀ c, c.level < a.level → Decomposition g p H x c →
      Roof g p x c → ChecksOn g p H x (core g x c)) :
    ChecksOn g p H x (segment g x r a.side) := by
  induction blocks with
  | nil => exact fun _ h => (not_le_of_gt h.2 h.1).elim
  | @cons c cs hc lev rest ih =>
    cases forest with
    | cons _ trap attr _ sub tail =>
      have lt : c.side < a.side := rest.bound
      have low : c.head.val ≤ c.side.val :=
        Nat.le_trans (Nat.le_succ _) (c.next ▸ le_of_lt c.room : c.head.val + 1 ≤ c.side.val)
      have bound (u) (hu : segment g x c.head.val a.side u) :=
        roof u ⟨Nat.le_trans (Nat.le_of_lt start) hu.1, hu.2⟩
      have roofC : Roof g p x c := by
        intro u hu no w
        by_cases f : c.head ≤ x w.val
        · have own : g.owned u = !p := other_owner no (by cases p <;> decide)
          exact (trap.closed u hu own w ⟨f, bound u (trap.sub u hu) no w⟩).2
        · exact lt_of_lt_of_le (Std.not_le.mp f) low
      intro u hu
      by_cases earlier : x u < c.side
      · exact child c (by omega) sub roofC u ⟨hu.1, earlier⟩
      by_cases eq : x u = c.side
      · have pos := H.atSide hc (lt_of_lt_of_le lt (le_top _))
        have pri := prio u ⟨Nat.le_trans (Nat.le_of_lt start) hu.1, hu.2⟩
        have ne : g.priority u ≠ a.level := fun e => ne_of_lt
          (show a.head < x u from Nat.lt_of_lt_of_le start hu.1) (pri.2.mp e).symm
        refine ⟨?_, read_lazy roof (Nat.le_of_lt start) low pos
          (T := core g x c) (fun _ _ h => h.2) attr eq⟩
        unfold Tree.Fits
        rw [eq, pos, lev]
        exact Nat.lt_of_le_of_ne pri.1 ne
      · rw [after_block low attr] at tail
        exact ih (by omega) tail u ⟨show c.side < x u from
          lt_of_le_of_ne (Std.not_lt.mp earlier) (Ne.symm eq), hu.2⟩

private theorem read_node {a : Node l} (tree : Decomposition g p H x a)
    (roof : Roof g p x a) : ChecksOn g p H x (core g x a) := by
  cases tree with
  | node ha tot prio attr forest =>
    intro u hu
    have ht : a.head < a.tail := Nat.le_of_eq a.next.symm
    by_cases head : x u = a.head
    · simp only [Tree.Fits, Check, head, ha, Position.accepts]
      refine ⟨(prio u hu).2.mpr head, ?_, fun no w _ => roof u hu no w⟩
      intro _
      obtain ⟨w, hw⟩ := tot u hu
      exact ⟨w, trivial, hw.2⟩
    by_cases tail : x u = a.tail
    · have low := Nat.le_of_lt (show a.head.val < a.tail.val from ht)
      have pri := prio u hu
      refine ⟨?_, read_lazy roof (Nat.le_refl _) low (H.atTail ha)
        (T := fun z => g.priority z = a.level) ?_ attr tail⟩
      · unfold Tree.Fits
        rw [tail, H.atTail ha]
        exact Nat.lt_of_le_of_ne pri.1 (fun e => head (pri.2.mp e))
      · intro w hw h
        rw [(prio w hw).2.mp h]
        exact ht
    · rw [after_block (le_of_lt ht) attr] at forest
      have above : a.tail.val ≤ (x u).val := by
        rw [a.next]; exact lt_of_le_of_ne (show a.head ≤ x u from hu.1) (Ne.symm head)
      refine read_forest roof prio (H.layout ha) (Nat.lt_succ_of_lt ht) forest ?_ u
        ⟨show a.tail < x u from lt_of_le_of_ne above (Ne.symm tail), hu.2⟩
      intro c lt sub roofC
      exact read_node sub roofC
termination_by a.level

theorem embedded_valid (tree : Decomposition g p H x H.root)
    (trap : Trap g (!p) (whole g) (core g x H.root)) : Valid g p H x := by
  have roof : Roof g p x H.root := by
    intro u hu no w
    exact (trap.closed u hu (other_owner no (by cases p <;> decide)) w trivial).2
  have ok (u : g.Vertex) : H.Fits (x u) (g.priority u) ∧ Check g p H (whole g) x u := by
    by_cases lt : x u < top l
    · rw [← H.finish] at lt
      exact read_node tree roof u ⟨by rw [H.start]; exact Nat.zero_le _, lt⟩
    · have eq := le_antisymm (le_top (x u)) (Std.not_lt.mp lt)
      simp [Tree.Fits, Check, eq, H.atTop, Position.accepts]
  exact ⟨fun u => (ok u).1, fun u => (ok u).2⟩

theorem covers_embedded (tree : Decomposition g p H x H.root)
    (trap : Trap g (!p) (whole g) (core g x H.root)) (hv : core g x H.root v) :
    cold g p H v < top l :=
  lt_of_le_of_lt (cold_least (embedded_valid tree trap) v) (lt_of_lt_of_le hv.2 (le_top _))

end PrefixFloors.AD
