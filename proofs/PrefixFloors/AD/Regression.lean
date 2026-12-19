import PrefixFloors.AD.Symmetric

namespace PrefixFloors.AD.Regression
open Std

/-- tests/test_ad_sym.c, higher_side_entry. The lower root is Odd.
Both vertices are Even-owned. -/
def game : Game 2 where
  active _ := true
  edges u := if u = 0 then [0] else [u, 0]
  total u _ := ⟨0, by split <;> simp, rfl⟩
  owned _ := false
  priority u := if u = 0 then 1 else 0

def a : Node 2 := ⟨0, 1, 2, 1, rfl, by decide⟩
def b : Node 5 := ⟨0, 1, 5, 2, rfl, by decide⟩
def c : Node 5 := ⟨2, 3, 4, 0, rfl, by decide⟩

private def oddPos (i : Label 2) : Position 2 :=
  if i = 0 then .regular a else if i = top 2 then .top else .lazy 1

private def evenPos (i : Label 5) : Position 5 :=
  if i = 0 then .regular b else if i = 2 then .regular c else
  if i = top 5 then .top else if i = 3 then .lazy 0 else .lazy 2

private theorem oddHead {j : Node 2} (h : oddPos j.head = .regular j) : j = a := by
  unfold oddPos at h
  split at h
  · cases h; rfl
  · split at h <;> contradiction

private theorem evenHead {j : Node 5} (h : evenPos j.head = .regular j) : j = b ∨ j = c := by
  unfold evenPos at h
  split at h
  · cases h; exact .inl rfl
  split at h
  · cases h; exact .inr rfl
  split at h
  · contradiction
  · split at h <;> contradiction

def odd : Tree 2 where
  odd := true
  pos := oddPos
  root := a
  children _ := []
  start := rfl
  finish := rfl
  atRoot := rfl
  atTop := rfl
  onlyTop i h := by unfold oddPos at h; split at h <;> simp_all
  atHead := by
    intro i j h
    unfold oddPos at h
    split at h
    · cases h; assumption
    · split at h <;> contradiction
  parity := by intro j h; rw [oddHead h]; rfl
  atTail := by intro j h; rw [oddHead h]; rfl
  atSide := by intro j h; rw [oddHead h]; intro lt; exact (not_le_of_gt lt (le_refl _)).elim
  layout := by intro j h; rw [oddHead h]; exact .nil

def even : Tree 5 where
  odd := false
  pos := evenPos
  root := b
  children j := if j.head = 0 then [c] else []
  start := rfl
  finish := rfl
  atRoot := rfl
  atTop := rfl
  onlyTop := by
    intro i h
    unfold evenPos at h
    split at h
    · contradiction
    split at h
    · contradiction
    split at h
    · assumption
    · split at h <;> contradiction
  atHead := by
    intro i j h
    unfold evenPos at h
    split at h
    · cases h; assumption
    split at h
    · cases h; assumption
    split at h
    · contradiction
    · split at h <;> contradiction
  parity := by intro j h; rcases evenHead h with rfl | rfl <;> rfl
  atTail := by intro j h; rcases evenHead h with rfl | rfl <;> rfl
  atSide := by
    intro j h
    rcases evenHead h with rfl | rfl
    · intro lt; exact (not_le_of_gt lt (le_refl _)).elim
    · intro _; rfl
  layout := by
    intro j h
    rcases evenHead h with rfl | rfl
    · exact Blocks.cons (c := c) (cs := []) rfl rfl .nil
    · exact .nil

noncomputable abbrev f := start game odd even
def u : game.Vertex := ⟨0, rfl⟩
def v : game.Vertex := ⟨1, rfl⟩

private theorem self (w : game.Vertex) (q : Bool)
    (pre : Pre game q (whole game) w (fun z => z = w)) {p} (opp : p ≠ q)
    {x : State 2 l} : ¬ Down game p (whole game) x (x w) w := by
  intro hit
  refine Reach.induct hit (C := fun z => z ≠ w)
    (fun z _ lt eq => ne_of_lt lt (congrArg (fun t : game.Vertex => x t) eq)) ?_ rfl
  intro z _ _ hp eq
  subst z
  obtain ⟨_, _, ne, same⟩ := hp.meet pre opp
  exact ne same

private theorem atV : Pre game false (whole game) v (fun z => z = v) :=
  ⟨fun _ => ⟨⟨v, by decide⟩, trivial, rfl⟩, fun h => (h rfl).elim⟩

private theorem atU : Pre game true (whole game) u (fun z => z = u) := by
  refine ⟨fun h => (Bool.false_ne_true h).elim, fun _ w _ => Subtype.ext ?_⟩
  have hw : w.val.val ∈ [0] := w.property
  exact List.mem_singleton.mp hw

private theorem upper (w : game.Vertex) : f.y w = assign c (game.priority w) := by
  have low : game.priority w < b.level := by
    change (if w.val = 0 then 1 else 0) < 2
    split <;> decide
  have init : initial game even w = b.tail := by
    change (if game.active w then assign b (game.priority w) else 0) = b.tail
    simp [assign, w.property, low, Nat.ne_of_lt low]
  change move game even (whole game) (initial game even) b.tail (fun _ => False) w = _
  simp only [move, w.property, dite_true, init, whole, not_false_eq_true,
    and_self, ite_true]
  exact move_destination even.atRoot (even.layout even.atRoot) low

/-- Neither entry test passes. The surviving Even child contains v,
although v has already reached Odd TOP. -/
theorem higher_side_entry :
    ¬ f.lowerOK ∧ ¬ f.higherOK ∧ (f.child c).D v ∧
    (f.child c).y v = top 2 ∧ Entry (f.child c) ∧ ∃ z, Solve game f z := by
  have cover : Covers game odd := by
    intro w
    change (if w.val = 0 then 1 else 0) ≤ 1
    split <;> decide
  have entry : Entry f := start_entry cover rfl
  have descent := repair (c := c) entry.toReady rfl rfl (by decide)
  have noTop : ¬ f.topAttr v := by
    intro hit
    exact attr_avoids (U := fun z => z = v) (q := false) (show true ≠ false by decide)
      (fun z _ eq => by subst z; exact atV)
      (fun z _ ht eq => by subst z; exact (show (0 : Nat) ≠ 1 by decide) ht) hit rfl
  have inCore : c.Core (f.transfer c v) := by
    unfold Frame.transfer
    rw [raise_off noTop, upper]
    exact ⟨by decide, by decide⟩
  have noEscape : ¬ f.escaping c v := by
    intro hit
    exact attr_avoids (U := fun z => z = v) (q := false) (show true ≠ false by decide)
      (fun z _ eq => by subst z; exact atV)
      (fun z _ bad eq => by subst z; exact bad inCore) hit rfl
  refine ⟨?_, ?_, ⟨trivial, noEscape⟩, ?_, descent.entry, solve_exists entry⟩
  · intro yes
    exact self v false atV (show true ≠ false by decide) (x := f.x) (yes v trivial).2
  · intro yes
    have check := (yes u trivial).2
    have pos : f.K.pos (f.y u) = .lazy 2 := by rw [upper]; rfl
    simp only [Check, pos] at check
    exact self u true atU (show false ≠ true by decide) (x := f.y) check
  · have past : a.tail < f.lowerMove v :=
      move_past (g := game) (v := v) (D := f.D) trivial noTop (le_refl _) (by decide)
    exact le_antisymm (le_top _) past

end PrefixFloors.AD.Regression
