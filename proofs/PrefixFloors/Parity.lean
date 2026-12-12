import PrefixFloors.Host

namespace PrefixFloors
open Std

abbrev Game.Vertex (g : Game n) := {v : Fin n // g.active v}
abbrev Game.Move (g : Game n) (v : g.Vertex) := {w : g.Vertex // w.val ∈ g.succ v.val}

/-- Only the owner's choices are used at a vertex. -/
abbrev Game.Strategy (g : Game n) := (v : g.Vertex) → g.Move v

def Game.next (g : Game n) (p o : g.Strategy) (v : g.Vertex) : g.Move v :=
  if g.owned v then p v else o v

def Game.play (g : Game n) (p o : g.Strategy) (v : g.Vertex) : Nat → g.Vertex
  | 0 => v
  | i+1 => (g.next p o (g.play p o v i)).val

/-- A positive return in a positional play repeats forever. The interval
[start, stop) contains a vertex of highest priority at peak. -/
structure CyclePeak {α : Type} (path : Nat → α) (priority : α → Nat) (start stop peak : Nat) : Prop where
  loop : path start = path stop
  left : start ≤ peak
  right : peak < stop
  highest : ∀ i, start ≤ i → i < stop → priority (path i) ≤ priority (path peak)

theorem Game.play_lasso (g : Game n) (p o : g.Strategy) (v : g.Vertex) :
    let path := g.play p o v
    ∃ a b k, CyclePeak path (fun w => g.priority w) a b k ∧
      ∀ d, path (a+d) = path (b+d) := by
  intro path
  let visits := (List.range (n+1)).map (fun i => (path i).val)
  have repeatVisit : ∃ a b, a < b ∧ path a = path b := by
    apply Classical.byContradiction
    intro noRepeat
    have nd : visits.Nodup := by
      apply List.pairwise_iff_getElem.mpr
      intro i j hi hj lt eq
      exact noRepeat ⟨i, j, lt, Subtype.ext (by simpa [visits] using eq)⟩
    have := nd.length_le_of_subset (l₂ := List.finRange n) (fun _ _ => List.mem_finRange _)
    simp [visits] at this
    omega
  obtain ⟨a, b, lt, loop⟩ := repeatVisit
  let times := List.range' a (b-a)
  have mem {i} : i ∈ times ↔ a ≤ i ∧ i < b := by
    simp [times, List.mem_range'_1, Nat.add_sub_of_le (Nat.le_of_lt lt)]
  have nonempty : times ≠ [] := List.ne_nil_of_mem (mem.mpr ⟨Nat.le_refl _, lt⟩)
  let k := times.maxOn (fun i => g.priority (path i)) nonempty
  have hk : k ∈ times := List.maxOn_mem ..
  refine ⟨a, b, k, ⟨loop, (mem.mp hk).1, (mem.mp hk).2, fun _ hi hj =>
    List.le_apply_maxOn_of_mem (f := fun i => g.priority (path i)) (mem.mpr ⟨hi, hj⟩)⟩, ?_⟩
  intro d
  induction d with
  | zero => exact loop
  | succ d ih => exact congrArg (fun u => (g.next p o u).val) ih

/-- Max-parity on the eventual cycle of a positional strategy pair. -/
def Wins (g : Game n) (odd : Bool) (path : Nat → g.Vertex) : Prop :=
  ∀ a b k, CyclePeak path (fun v => g.priority v) a b k → (g.priority (path k)) % 2 = odd.toNat

def OpponentWins (g : Game n) (odd : Bool) (v : g.Vertex) : Prop :=
  ∃ o : g.Strategy, ∀ p : g.Strategy, Wins g (!odd) (g.play p o v)

/-- One positional strategy keeps the region closed against every opponent
choice (a trap for the opponent), and wins from each of its vertices. -/
def Dominion (g : Game n) (odd : Bool) (region : g.Vertex → Prop) : Prop :=
  ∃ p : g.Strategy, ∀ v, region v → ∀ o : g.Strategy,
    region (g.next p o v).val ∧ Wins g odd (g.play p o v)

private theorem succ_nonempty (g : Game n) (v : g.Vertex) : g.succ v ≠ [] := by
  obtain ⟨w, hw, ha⟩ := g.total v v.property
  exact List.ne_nil_of_mem (List.mem_filter.mpr ⟨hw, ha⟩ : w ∈ g.succ v)

def measureStrategy (g : Game n) (H : Host l) (x : State n l) : g.Strategy := fun v =>
  let f := fun w => H.step (g.priority v) (x w)
  let w := (g.succ v).minOn f (succ_nonempty g v)
  have hw : w ∈ g.succ v := List.minOn_mem ..
  ⟨⟨w, (List.mem_filter.mp hw).2⟩, hw⟩

theorem measure_move (g : Game n) (H : Host l) {x} (valid : Valid (g.requirement H) x)
    (o : g.Strategy) (v : g.Vertex) :
    H.step (g.priority v) (x (g.next (measureStrategy g H x) o v).val) ≤ x v := by
  apply le_trans _ (valid v)
  simp only [Game.requirement, v.property, ite_true, Game.next]
  cases g.owned v <;> simp only [Bool.false_eq_true, ite_false, ite_true]
  · exact le_maximum (f := fun w => H.step (g.priority v) (x w)) (o v).property
  · exact le_minimum (fun _ hw => List.apply_minOn_le_of_mem (f := fun w => H.step (g.priority v) (x w)) hw)

namespace Strahler

private theorem cut_cut (x : Word) {r s : Nat} (h : r ≤ s) : cut r (cut s x) = cut r x := by
  induction x generalizing r s with
  | nil => cases r <;> cases s <;> rfl
  | cons a xs ih =>
    cases r with
    | zero => simp [cut]
    | succ r =>
      cases s with
      | zero => omega
      | succ s =>
        simp only [cut, List.cons.injEq, true_and]
        split <;> apply ih <;> omega

/-- A finite upper bound on the transition satisfies its actual truncated-word
comparison, including the strict comparison at the edge's own priority. -/
private theorem transition_accepts {xs : Domain} (sorted : xs.Pairwise (· < ·))
    {r strict} {x y : Label xs.length} (hx : x.val < xs.length) (hy : y.val < xs.length)
    (edge : transition xs r strict x ≤ y) :
    accepts strict (cut r xs[x.val]) (cut r xs[y.val]) := by
  simp only [transition, dite_eq_left hx] at edge
  have found := List.findIdx_getElem (w := Nat.lt_of_le_of_lt edge hy)
  have le := cut_mono (leaf_mono sorted edge hy) r
  cases strict <;> simp only [accepts, Bool.false_eq_true, ite_false, ite_true,
    decide_eq_true_eq] at found ⊢
  · exact le_trans found le
  · exact lt_of_lt_of_le found le

private theorem finite_of_step_le (H : Host l) {q} {x y : Label l}
    (edge : H.step q x ≤ y) (hy : y.val < l) : x.val < l := by
  apply Classical.byContradiction
  intro h
  have eq : x = top l := Fin.ext (by have := x.isLt; change x.val = l; omega)
  rw [eq, H.step_top] at edge
  exact Nat.not_le_of_lt hy edge

/-- The measure strategy keeps finite labels and wins every positional play
from one. Compare all edges of a cycle at the cutoff of its highest priority. -/
theorem finite_wins (g : Game n) (m e t : Nat) (odd : Bool) {x}
    (valid : Valid (g.requirement (host m e t odd)) x) (v : g.Vertex)
    (finite : (x v).val < (leaves m e t).length) (o : g.Strategy) :
    Wins g odd (g.play (measureStrategy g (host m e t odd) x) o v) := by
  let H := host m e t odd
  let path := g.play (measureStrategy g H x) o v
  let q := fun i => g.priority (path i)
  have edge (i) : H.step (q i) (x (path (i+1))) ≤ x (path i) :=
    measure_move g H valid o (path i)
  have fin (i) : (x (path i)).val < (leaves m e t).length := by
    induction i with
    | zero => exact finite
    | succ i ih => exact finite_of_step_le H (edge i) ih
  let word := fun i => (leaves m e t)[(x (path i)).val]'(fin i)
  let keep := retained odd (m+e)
  have comparison (i) : accepts (strictAt odd (q i))
      (cut (keep (q i)) (word (i+1))) (cut (keep (q i)) (word i)) :=
    transition_accepts (leaves_sorted ..) (fin _) (fin _) (edge i)
  intro a b k cycle
  change q k % 2 = odd.toNat
  apply Classical.byContradiction
  intro bad
  let key := fun i => cut (keep (q k)) (word i)
  have strict : key (k+1) < key k := by
    simpa [key, strictAt, accepts, bad] using comparison k
  have step (i) (ha : a ≤ i) (hb : i < b) : key (i+1) ≤ key i := by
    have cmp := comparison i
    have le : cut (keep (q i)) (word (i+1)) ≤ cut (keep (q i)) (word i) := by
      cases h : strictAt odd (q i) with
      | false => simpa [accepts, h] using cmp
      | true => exact le_of_lt (by simpa [accepts, h] using cmp)
    have qi : q i ≤ q k := cycle.highest i ha hb
    have nested : keep (q k) ≤ keep (q i) := by unfold keep retained; omega
    simpa only [key, cut_cut _ nested] using cut_mono le (keep (q k))
  have interval (i j) (ha : a ≤ i) (hij : i ≤ j) (hb : j ≤ b) : key j ≤ key i := by
    induction hij with
    | refl => exact le_refl _
    | step h ih => exact le_trans (step _ (Nat.le_trans ha h) (by omega)) (ih (by omega))
  have before := interval a k (Nat.le_refl _) cycle.left (Nat.le_of_lt cycle.right)
  have after := interval (k+1) b (Nat.le_succ_of_le cycle.left) cycle.right (Nat.le_refl _)
  have down := lt_of_le_of_lt after (lt_of_lt_of_le strict before)
  have loop : path a = path b := cycle.loop
  have same : key a = key b := by simp only [key, word, loop]
  exact (ne_of_lt down) same.symm

theorem finite_dominion (g : Game n) (m e t : Nat) (odd : Bool) {x}
    (valid : Valid (g.requirement (host m e t odd)) x) :
    Dominion g odd (fun v => (x v).val < (leaves m e t).length) := by
  refine ⟨measureStrategy g _ x, fun v hv o => ⟨?_, finite_wins g m e t odd valid v hv o⟩⟩
  exact finite_of_step_le (host m e t odd) (measure_move g _ valid o v) hv

theorem opponent_winning_certified (g : Game n) (m e t : Nat) (odd : Bool) {v : g.Vertex}
    (win : OpponentWins g odd v) : Certified g (host m e t odd) v := by
  rintro ⟨x, valid, finite⟩
  have fin : (x v).val < (leaves m e t).length := by
    apply Nat.lt_of_le_of_ne (Nat.le_of_lt_succ (x v).isLt)
    exact fun eq => finite (Fin.ext eq)
  obtain ⟨o, wins⟩ := win
  have player := finite_wins g m e t odd valid v fin o
  let p := measureStrategy g (host m e t odd) x
  have opponent := wins p
  obtain ⟨a, b, k, cycle, _⟩ := g.play_lasso p o v
  have both := (player a b k cycle).symm.trans (opponent a b k cycle)
  cases odd <;> contradiction

end Strahler
end PrefixFloors
