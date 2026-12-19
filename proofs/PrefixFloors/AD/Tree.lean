import PrefixFloors.Game

namespace PrefixFloors.AD
open Std

/-- Ordinals in the flattened ordered host. The side belongs to the parent
block. At the root the same ordinal denotes TOP. -/
structure Node (l : Nat) where
  head : Label l
  tail : Label l
  side : Label l
  level : Nat
  next : tail.val = head.val + 1
  room : tail < side

def Node.Core (a : Node l) (i : Label l) := a.head ≤ i ∧ i < a.side

theorem core_membership {a : Node l} {i : Label l} (lo : a.head ≤ i) :
    a.Core i ↔ i < a.side := ⟨And.right, fun h => ⟨lo, h⟩⟩

theorem core_no_reentry {a : Node l} {i j : Label l} (lo : a.head ≤ i)
    (out : ¬ a.Core i) (inc : i ≤ j) : ¬ a.Core j :=
  fun h => out ⟨lo, lt_of_le_of_lt inc h.2⟩

inductive Position (l : Nat) where
  | regular (a : Node l)
  | lazy (limit : Nat) -- strict priority bound, including zero for an unusable tail
  | top

def Position.accepts (pos : Position l) (priority : Nat) : Prop :=
  match pos with
  | .regular a => priority = a.level
  | .lazy d => priority < d
  | .top => True

/-- The cursor starts just after the tail. Each child consumes exactly
its core and one side. Exhaustion leaves the cursor at the parent's side. -/
inductive Blocks (pos : Label l → Position l) (height stop : Nat) :
    Nat → List (Node l) → Prop
  | nil : Blocks pos height stop stop []
  | cons {c cs} : pos c.head = .regular c → c.level + 2 = height →
      Blocks pos height stop (c.side.val + 1) cs →
      Blocks pos height stop c.head.val (c :: cs)

structure Tree (l : Nat) where
  odd : Bool
  pos : Label l → Position l
  root : Node l
  children : Node l → List (Node l)
  start : root.head = 0
  finish : root.side = top l
  atRoot : pos root.head = .regular root
  atTop : pos (top l) = .top
  onlyTop : ∀ i, pos i = .top → i = top l
  atHead : ∀ {i a}, pos i = .regular a → i = a.head
  parity : ∀ {a}, pos a.head = .regular a → a.level % 2 = odd.toNat
  atTail : ∀ {a}, pos a.head = .regular a → pos a.tail = .lazy a.level
  atSide : ∀ {a}, pos a.head = .regular a → a.side < top l →
    pos a.side = .lazy (a.level + 2)
  layout : ∀ {a}, pos a.head = .regular a →
    Blocks pos a.level a.side.val (a.tail.val + 1) (children a)

variable {H : Tree l} {a b : Node l} {i : Label l} {d r s : Nat} {cs : List (Node l)}

abbrev Tree.Has (H : Tree l) (a : Node l) := H.pos a.head = .regular a
abbrev Tree.Fits (H : Tree l) (i : Label l) (q : Nat) := (H.pos i).accepts q

theorem le_top (i : Label l) : i ≤ top l := Nat.le_of_lt_succ i.isLt

theorem Tree.head {H : Tree l} (h : H.pos i = .regular a) : H.Has a :=
  by rw [H.atHead h] at h; exact h

theorem Blocks.bound {pos : Label l → Position l} (h : Blocks pos d s r cs) : r ≤ s := by
  induction h with
  | nil => exact Nat.le_refl _
  | @cons c _ _ _ _ ih => have h₁ := c.next; have h₂ : c.tail.val < c.side.val := c.room; omega

theorem Blocks.locate (h : Blocks H.pos d s r cs) (lo : r ≤ i.val) (hi : i.val < s) :
    ∃ c, H.Has c ∧ c.level + 2 = d ∧ c.head ≤ i ∧ i ≤ c.side ∧ c.side.val < s := by
  induction h with
  | nil => omega
  | @cons c _ hc lev rest ih =>
    by_cases earlier : i ≤ c.side
    · exact ⟨c, hc, lev, lo, earlier, rest.bound⟩
    · exact ih (show c.side < i from Std.not_le.mp earlier)

/-- An occupied position strictly after a head in its core has lower
priority. Any regular position there has its entire block inside. -/
theorem inside {a : Node l} (ha : H.Has a) (lo : a.head < i) (hi : i < a.side) :
    (∀ q, H.Fits i q → q < a.level) ∧
    (∀ b, H.pos i = .regular b → b.side ≤ a.side) := by
  have next := a.next
  by_cases tail : i = a.tail
  · subst i
    simp [Tree.Fits, H.atTail ha, Position.accepts]
  obtain ⟨c, hc, lev, left, right, lt⟩ :=
    (H.layout ha).locate (i := i)
      (show a.tail < i from lt_of_le_of_ne (show a.tail.val ≤ i.val by
        rw [next]; exact lo) (Ne.symm tail)) hi
  by_cases side : i = c.side
  · subst i
    have cs := H.atSide hc (lt_of_lt_of_le (show c.side < a.side from lt) (le_top _))
    simp [Tree.Fits, cs, Position.accepts, lev]
  by_cases head : i = c.head
  · subst i
    unfold Tree.Has at hc
    simp [Tree.Fits, hc, Position.accepts]
    exact ⟨by omega, le_of_lt (show c.side < a.side from lt)⟩
  have sub := inside hc (lt_of_le_of_ne left (Ne.symm head)) (lt_of_le_of_ne right side)
  exact ⟨fun q fit => Nat.lt_trans (sub.1 q fit) (by omega),
    fun b hb => le_trans (sub.2 b hb) (le_of_lt (show c.side < a.side from lt))⟩
termination_by a.level
decreasing_by omega

theorem core_priority (ha : H.Has a) (mem : a.Core i) {q} (fit : H.Fits i q) :
    q ≤ a.level ∧ (q = a.level ↔ i = a.head) := by
  by_cases eq : i = a.head
  · subst i
    unfold Tree.Has at ha
    simp [Tree.Fits, ha, Position.accepts] at fit
    simp [fit]
  have lt := (inside ha (lt_of_le_of_ne mem.1 (Ne.symm eq)) mem.2).1 q fit
  exact ⟨Nat.le_of_lt lt, iff_of_false (Nat.ne_of_lt lt) eq⟩

theorem core_nested (ha : H.Has a) (mem : a.Core i) (hb : H.pos i = .regular b) :
    b.side ≤ a.side := by
  by_cases eq : i = a.head
  · rw [eq, ha] at hb
    cases hb
    exact le_refl _
  exact (inside ha (lt_of_le_of_ne mem.1 (Ne.symm eq)) mem.2).2 b hb

theorem side_fits (ha : H.Has a) {q} (bound : q ≤ a.level + 1) :
    H.Fits a.side q := by
  unfold Tree.Fits
  by_cases eq : a.side = top l
  · rw [eq, H.atTop]; trivial
  rw [H.atSide ha (lt_of_le_of_ne (le_top _) eq)]
  exact Nat.lt_succ_of_le bound

end PrefixFloors.AD
