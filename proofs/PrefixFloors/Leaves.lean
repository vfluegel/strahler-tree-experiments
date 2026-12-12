import Init

namespace PrefixFloors.Strahler

/-- Each component ends in symbol 1. Its zero and one bits are symbols 0 and 2.
Lexicographic order on the serialization is therefore the compact string order. -/
abbrev Word := List Nat
abbrev Domain := List Word

def tag (a : Nat) (xs : Domain) := xs.map (a :: ·)
def fork (side middle : Domain) := tag 0 side ++ tag 1 middle ++ tag 2 side

/-- The suffix at exhausted budget, with m nonempty and e empty components. -/
def chain : Nat → Nat → Word
  | 0, e => List.replicate e 1
  | m+1, e => 0 :: 1 :: chain m e

/-- V's two copies of its smaller-budget self flank a U subtree. -/
def vLeaves (child : Nat → Domain) : Nat → Domain
  | 0 => tag 1 (child 0)
  | t+1 => fork (vLeaves child t) (child (t+1))

/-- The extra-height recursion of U, given the subhosts with one fewer nonempty component. -/
def uLayer (m : Nat) (child : Nat → Nat → Domain) : Nat → Nat → Domain
  | e, 0 => [chain (m+1) e]
  | 0, t+1 => tag 0 (vLeaves (child 0) (t+1))
  | e+1, t+1 => fork (vLeaves (child (e+1)) (t+1)) (uLayer m child e (t+1))
termination_by structural e _ => e

/-- U(k,t,h) with m = k-1 nonempty components and e = h-k empty ones. -/
def leaves : Nat → Nat → Nat → Domain
  | 0 => fun e _ => [chain 0 e]
  | m+1 => uLayer m (leaves m)

private theorem tag_sorted (a) {xs : Domain} (h : xs.Pairwise (· < ·)) :
    (tag a xs).Pairwise (· < ·) := by
  simpa only [tag, List.pairwise_map, List.cons_lt_cons_self] using h

private theorem fork_sorted {s c : Domain} (hs : s.Pairwise (· < ·)) (hc : c.Pairwise (· < ·)) :
    (fork s c).Pairwise (· < ·) := by
  simp only [fork, tag, List.pairwise_append, List.pairwise_map, List.cons_lt_cons_self,
    List.mem_append, List.mem_map, forall_exists_index, and_imp, forall_apply_eq_imp_iff₂]
  grind [List.cons_lt_cons_iff]

private theorem v_sorted {child : Nat → Domain} (h : ∀ t, (child t).Pairwise (· < ·)) (t) :
    (vLeaves child t).Pairwise (· < ·) := by
  induction t with
  | zero => exact tag_sorted _ (h 0)
  | succ t ih => exact fork_sorted ih (h _)

theorem leaves_sorted (m e t) : (leaves m e t).Pairwise (· < ·) := by
  induction m generalizing e t with
  | zero => simp [leaves]
  | succ m ih =>
    induction e generalizing t with
    | zero =>
      cases t with
      | zero => simp [leaves, uLayer]
      | succ t => exact tag_sorted 0 (v_sorted (ih 0) (t+1))
    | succ e inner =>
      cases t with
      | zero => simp [leaves, uLayer]
      | succ t => exact fork_sorted (v_sorted (ih _) _) (inner _)

def zeros (t : Nat) (rest : Word) := List.replicate t 0 ++ rest

@[simp] theorem zeros_zero (x) : zeros 0 x = x := rfl
@[simp] theorem zeros_succ (t x) : zeros (t+1) x = 0 :: zeros t x := by
  simp [zeros, List.replicate_succ]

def bottomWord : Nat → Nat → Nat → Word
  | 0, e, _ => chain 0 e
  | m+1, e, t => zeros (t+1) (1 :: chain m e)

private theorem zero_budget (m e) : leaves m e 0 = [chain m e] := by
  cases m <;> cases e <;> rfl

private theorem v_first {child : Nat → Domain} {x} (hc : child 0 = [x]) (t) :
    ∃ tail, vLeaves child t = zeros t (1 :: x) :: tail := by
  induction t with
  | zero => exact ⟨[], by simp [vLeaves, hc, tag]⟩
  | succ t ih =>
    obtain ⟨tail, ht⟩ := ih
    simp [vLeaves, fork, tag, ht]

theorem leaves_first (m e t) : ∃ tail, leaves m e t = bottomWord m e t :: tail := by
  cases m with
  | zero => exact ⟨[], by simp [leaves, bottomWord]⟩
  | succ m =>
    cases t with
    | zero => rw [zero_budget]; exact ⟨[], rfl⟩
    | succ t =>
      obtain ⟨tail, ht⟩ := v_first (zero_budget m e) (t+1)
      cases e <;> simp [leaves, uLayer, ht, bottomWord, fork, tag]

private theorem v_first_two {child : Nat → Domain} {x y tail}
    (hc : child 0 = [x]) (hc₁ : child 1 = y :: tail) (t) :
    ∃ rest, vLeaves child (t+1) =
      zeros (t+1) (1 :: x) :: zeros t (1 :: y) :: rest := by
  induction t with
  | zero => simp [vLeaves, fork, tag, hc, hc₁]
  | succ t ih =>
    obtain ⟨rest, hr⟩ := ih
    rw [vLeaves, hr]
    simp [fork, tag]

/-- At positive budget t+1, the parent of the first root string frees one bit
for the least completion of the suffix. This is the decrement/move-zero rule. -/
theorem leaves_first_two (m e t) : ∃ tail, leaves (m+1) e (t+1) =
    bottomWord (m+1) e (t+1) :: zeros (t+1) (1 :: bottomWord m e 1) :: tail := by
  obtain ⟨tail, ht⟩ := leaves_first m e 1
  obtain ⟨rest, hr⟩ := v_first_two (zero_budget m e) ht t
  cases e <;> simp [leaves, uLayer, bottomWord, hr, fork, tag]

/-- The used entries of PMMeasure's levels and bits arrays, in parallel. -/
def storage : Word → Nat → List (Nat × Bool)
  | [], _ => []
  | a :: xs, level => if a = 1 then storage xs (level+1)
    else (level, a == 2) :: storage xs level

private theorem storage_empty (e level) : storage (chain 0 e) level = [] := by
  induction e generalizing level with
  | zero => rfl
  | succ e ih => simpa [chain, List.replicate_succ, storage] using ih (level+1)

private theorem storage_zeros (n rest level) :
    storage (zeros n rest) level = List.replicate n (level, false) ++ storage rest level := by
  induction n with
  | zero => rfl
  | succ n ih => simp [storage, ih, List.replicate_succ]

/-- At budget t+1 the changed offset is t+1. With only a root string
the last entry is dropped. Otherwise its level changes from zero to one. -/
theorem storage_second (m e t) :
    let b := storage (bottomWord (m+1) e (t+1)) 0
    let s := storage (zeros (t+1) (1 :: bottomWord m e 1)) 0
    s = if m = 0 then b.dropLast else b.set (t+1) (1, false) := by
  cases m with
  | zero => simp only [bottomWord, storage_zeros, storage, storage_empty, ite_true,
      List.append_nil, List.dropLast_replicate, Nat.add_one_sub_one]
  | succ m =>
    simp only [bottomWord, storage_zeros, storage, chain, Nat.reduceEqDiff, ite_false, ite_true]
    rw [List.replicate_succ' (n := t+1), List.append_assoc, List.set_append_right]
    · simp [List.replicate_succ]
    · simp

theorem leaves_chain (m e t) (h : m = 0 ∨ t = 0) : leaves m e t = [chain m e] := by
  rcases h with rfl | rfl
  · simp [leaves]
  · exact zero_budget m e

end PrefixFloors.Strahler
