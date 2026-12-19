import PrefixFloors.Attractor

namespace PrefixFloors.AD

abbrev Region (g : Game n) := g.Vertex → Prop
def whole (g : Game n) : Region g := fun _ => True

variable {g : Game n} {p q : Bool} {D E S T U : Region g} {v : g.Vertex}

def Total (g : Game n) (D : Region g) :=
  ∀ v, D v → ∃ w : g.Move v, D w.val

theorem whole_total (g : Game n) : Total g (whole g) := by
  intro v _
  obtain ⟨w, hw, ha⟩ := g.total v v.property
  exact ⟨⟨⟨w, ha⟩, List.mem_filter.mpr ⟨hw, ha⟩⟩, trivial⟩

/-- Player true owns the vertices marked by g.owned. Player false owns the rest. -/
def Pre (g : Game n) (p : Bool) (D : Region g) (v : g.Vertex) (S : Region g) :=
  (g.owned v = p → ∃ w : g.Move v, D w.val ∧ S w.val) ∧
  (g.owned v ≠ p → ∀ w : g.Move v, D w.val → S w.val)

theorem Pre.map (h : Pre g p D v S) (f : ∀ w, D w → S w → T w) : Pre g p D v T := by
  constructor
  · intro own
    obtain ⟨w, hw, hs⟩ := h.1 own
    exact ⟨w, hw, f _ hw hs⟩
  · exact fun own w hw => f _ hw (h.2 own w hw)

theorem other_owner {x : Bool} (own : x ≠ p) (opp : p ≠ q) : x = q := by
  cases p <;> cases q <;> simp_all

theorem Pre.meet (h : Pre g p D v S) (k : Pre g q D v T) (opp : p ≠ q) :
    ∃ w : g.Move v, D w.val ∧ S w.val ∧ T w.val := by
  by_cases own : g.owned v = p
  · obtain ⟨w, hw, hs⟩ := h.1 own
    exact ⟨w, hw, hs, k.2 (own ▸ opp) w hw⟩
  · have eq := other_owner own opp
    obtain ⟨w, hw, ht⟩ := k.1 eq
    exact ⟨w, hw, h.2 own w hw, ht⟩

/-- Stages of reach-through-safe. The universal test ranges over D, even
when some edges leave S. -/
def Stage (g : Game n) (p : Bool) (D S T : Region g) : Nat → Region g
  | 0 => fun v => D v ∧ T v
  | i+1 => fun v => D v ∧ (T v ∨ (S v ∧ Pre g p D v (Stage g p D S T i)))

def Reach (g : Game n) (p : Bool) (D S T : Region g) (v : g.Vertex) :=
  ∃ i, Stage g p D S T i v

abbrev Attr (g : Game n) (p : Bool) (D T : Region g) := Reach g p D D T
abbrev Rest (g : Game n) (p : Bool) (D T : Region g) : Region g :=
  fun v => D v ∧ ¬ Attr g p D T v

theorem Reach.base (hd : D v) (ht : T v) : Reach g p D S T v := ⟨0, hd, ht⟩

theorem Reach.induct {C : Region g} (h : Reach g p D S T v)
    (base : ∀ u, D u → T u → C u)
    (step : ∀ u, D u → S u → Pre g p D u C → C u) : C v := by
  obtain ⟨i, hi⟩ := h
  induction i generalizing v with
  | zero => exact base v hi.1 hi.2
  | succ i ih =>
    rcases hi with ⟨hd, ht | ⟨hs, hp⟩⟩
    · exact base v hd ht
    · exact step v hd hs (hp.map fun _ _ hw => ih hw)

theorem Reach.domain (h : Reach g p D S T v) : D v :=
  h.induct (fun _ hd _ => hd) (fun _ hd _ _ => hd)

theorem Stage.inc {i j : Nat} (h : Stage g p D S T i v) (le : i ≤ j) :
    Stage g p D S T j v := by
  induction le with
  | refl => exact h
  | step _ ih =>
    rename_i k le
    clear h le
    induction k generalizing v with
    | zero => exact ⟨ih.1, .inl ih.2⟩
    | succ k prev =>
      rcases ih with ⟨hd, ht | ⟨hs, hp⟩⟩
      · exact ⟨hd, .inl ht⟩
      · exact ⟨hd, .inr ⟨hs, hp.map fun _ _ hw => prev hw⟩⟩

/-- A common finite stage suffices for all of a vertex's replies. -/
theorem Reach.step (hd : D v) (hs : S v) (hp : Pre g p D v (Reach g p D S T)) :
    Reach g p D S T v := by
  classical
  let time (w : Fin n) :=
    if ha : g.active w then
      if h : Reach g p D S T ⟨w, ha⟩ then h.choose else 0
    else 0
  let times := 0 :: (List.finRange n).map time
  let k := times.max (by simp [times])
  refine ⟨k+1, hd, .inr ⟨hs, hp.map ?_⟩⟩
  intro w _ hw
  have bound : time w ≤ k := List.le_max_of_mem (by simp [times])
  simp only [time, w.property, dite_true, hw] at bound
  exact Stage.inc hw.choose_spec bound

theorem Reach.mono (h : Reach g p D S T v) {S' T' : Region g}
    (safe : ∀ w, S w → S' w) (target : ∀ w, T w → T' w) :
    Reach g p D S' T' v :=
  h.induct (fun w hd ht => .base hd (target w ht))
    (fun w hd hs hp => .step hd (safe w hs) hp)

theorem Reach.restrict (h : Reach g p D S T v) (sub : ∀ w, E w → D w)
    (keep : ∀ u, E u → g.owned u = p → ∀ w : g.Move u, D w.val →
      (S w.val ∨ T w.val) → E w.val) (hv : E v) : Reach g p E S T v := by
  refine (h.induct (C := fun u => (S u ∨ T u) ∧ (E u → Reach g p E S T u))
    (fun _ _ ht => ⟨.inr ht, fun he => .base he ht⟩) ?_).2 hv
  intro u _ hs hp
  refine ⟨.inl hs, fun he => .step he hs ⟨?_, ?_⟩⟩
  · intro own
    obtain ⟨w, hd, hw, ih⟩ := hp.1 own
    have stay := keep u he own w hd hw
    exact ⟨w, stay, ih stay⟩
  · exact fun own w hw => (hp.2 own w (sub _ hw)).2 hw

/-- In a p-trap p cannot leave, and the other player can stay. -/
structure Trap (g : Game n) (p : Bool) (D E : Region g) : Prop where
  sub : ∀ v, E v → D v
  total : Total g E
  closed : ∀ v, E v → g.owned v = p → ∀ w : g.Move v, D w.val → E w.val

theorem rest_trap (tot : Total g D) (p : Bool) (T : Region g) :
    Trap g p D (Rest g p D T) := by
  have closed (u) (hu : Rest g p D T u) (own : g.owned u = p)
      (w : g.Move u) (hd : D w.val) : Rest g p D T w.val := by
    refine ⟨hd, fun h => hu.2 (.step hu.1 hu.1 ⟨fun _ => ⟨w, hd, h⟩, ?_⟩)⟩
    exact fun no => (no own).elim
  refine ⟨fun _ h => h.1, ?_, closed⟩
  intro u hu
  by_cases own : g.owned u = p
  · obtain ⟨w, hd⟩ := tot u hu.1
    exact ⟨w, closed u hu own w hd⟩
  · apply Classical.byContradiction
    intro none
    apply hu.2
    exact .step hu.1 hu.1 ⟨fun eq => (own eq).elim, fun _ w hd =>
      Classical.byContradiction (fun h => none ⟨w, hd, h⟩)⟩

theorem attr_avoids (opp : p ≠ q)
    (stay : ∀ u, D u → U u → Pre g q D u U) (target : ∀ u, D u → T u → ¬ U u)
    (h : Attr g p D T v) : ¬ U v := by
  refine h.induct (C := fun u => ¬ U u) target ?_
  intro u hd _ hp hu
  obtain ⟨_, _, no, yes⟩ := hp.meet (stay u hd hu) opp
  exact no yes

/-- An induced attractor still forces its target in the ambient game
if every omitted opponent reply already reaches the ambient target. -/
theorem ambient_reach (target : ∀ u, D u → T u → U u)
    (exit : ∀ u, D u → g.owned u ≠ p → ∀ w : g.Move u, ¬ D w.val → U w.val)
    (h : Attr g p D T v) :
    Reach g p (whole g) (fun u => Attr g p D T u ∧ ¬ U u) U v := by
  let R := Reach g p (whole g) (fun u => Attr g p D T u ∧ ¬ U u) U
  refine (h.induct (C := fun u => Attr g p D T u ∧ R u)
    (fun u hd ht => ⟨.base hd ht, .base trivial (target u hd ht)⟩) ?_).2
  intro u hd _ pre
  have here : Attr g p D T u := .step hd hd (pre.map fun _ _ hw => hw.1)
  refine ⟨here, ?_⟩
  by_cases hit : U u
  · exact .base trivial hit
  · refine Reach.step trivial ⟨here, hit⟩ ⟨?_, ?_⟩
    · intro own
      obtain ⟨w, _, _, hw⟩ := pre.1 own
      exact ⟨w, trivial, hw⟩
    · intro no w _
      by_cases inside : D w.val
      · exact (pre.2 no w inside).2
      · exact .base trivial (exit u hd no w inside)

/-- On the full active domain, the generalized attractor agrees with
the opponent closure used by prefix floors. -/
theorem opponent_attr_iff : Attr g false (whole g) T v ↔ OpponentAttr g T v := by
  constructor
  · intro h
    refine Reach.induct h (C := OpponentAttr g T) (fun _ _ ht => .base ht) ?_
    intro u _ _ hp
    cases own : g.owned u with
    | false =>
      obtain ⟨w, _, hw⟩ := hp.1 own
      exact .opponent own w hw
    | true => exact .player own (fun w => hp.2 (by simp [own]) w trivial)
  · intro h
    induction h with
    | base ht => exact .base trivial ht
    | opponent own w _ ih =>
      exact .step trivial trivial ⟨fun _ => ⟨w, trivial, ih⟩, fun no => (no own).elim⟩
    | player own _ ih =>
      exact .step trivial trivial ⟨fun no => (by simp [own] at no), fun _ w _ => ih w⟩

end PrefixFloors.AD
