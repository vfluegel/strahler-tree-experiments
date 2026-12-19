import PrefixFloors.AD.Return

namespace PrefixFloors.AD
open Std

namespace Frame

variable {g : Game n}

def lowerOK (f : Frame g l m) : Prop := IsAD g f.p f.H f.D f.a f.x
def higherOK (f : Frame g l m) : Prop := IsAD g f.q f.K f.D f.b f.y

def done (f : Frame g l m) : Answer g l m := ⟨f.x, f.y, f.D⟩
noncomputable def lowerWins (f : Frame g l m) : Answer g l m :=
  ⟨f.x, raise g f.D f.y f.b.side, f.D⟩
noncomputable def higherWins (f : Frame g l m) : Answer g l m :=
  ⟨raise g f.D f.x f.a.side, f.y, fun _ => False⟩

end Frame

/-- Algorithm 9. The Boolean distinguishes entry tests from the loop
on a suffix of the higher children. The empty child is an identity step. -/
inductive Trace (g : Game n) : {l m : Nat} → Frame g l m → Bool →
    List (Node m) → Answer g l m → Prop
  | empty {f : Frame g l m} {test cs} : (∀ u, ¬ f.D u) → Trace g f test cs f.done
  | lower {f : Frame g l m} {cs} : f.lowerOK → Trace g f true cs f.lowerWins
  | higher {f : Frame g l m} {cs} : ¬ f.lowerOK → f.higherOK → Trace g f true cs f.higherWins
  | enter {f : Frame g l m} {cs z} : ¬ f.lowerOK → ¬ f.higherOK →
      Trace g f false cs z → Trace g f true cs z
  | exhausted {f : Frame g l m} : Trace g f false [] f.done
  | step {f : Frame g l m} {c cs z w} : (∃ u, f.D u) →
      Trace g (f.child c) true (f.H.children f.a) z →
      Trace g (f.resume c z) false cs w → Trace g f false (c :: cs) w

abbrev Solve (g : Game n) (f : Frame g l m) (z : Answer g l m) :=
  Trace g f true (f.K.children f.b) z

variable {g : Game n} {f : Frame g l m} {cs : List (Node m)}
  {test : Bool} {z : Answer g l m} {r : Nat}

theorem lower_return (h : Ready f r) (yes : f.lowerOK) : Post f f.lowerWins :=
  ⟨fun _ hu => hu, h.left.id, winning_set h.left h.right h.opp h.parity h.total yes,
    fun _ hu no => (no hu).elim, fun _ hu => raise_to hu (h.right.upper _ hu)⟩

theorem higher_return (h : Ready f r) (yes : f.higherOK) : Post f f.higherWins :=
  ⟨fun _ hu => False.elim hu,
    winning_set h.right h.left (Ne.symm h.opp) (Ne.symm h.parity) h.total yes, h.right.id,
    fun _ hu _ => raise_to hu (h.left.upper _ hu), fun _ hu => False.elim hu⟩

theorem trace_safe (run : Trace g f test cs z) (h : Ready f r)
    (blocks : Blocks f.K.pos f.b.level f.b.side.val r cs) : Post f z := by
  induction run generalizing r with
  | empty none =>
    exact ⟨fun _ hu => hu, h.left.id, h.right.id, fun _ hu no => (no hu).elim,
      fun u hu => (none u hu).elim⟩
  | lower yes => exact lower_return h yes
  | higher _ yes => exact higher_return h yes
  | enter _ _ _ ih => exact ih h blocks
  | exhausted =>
    cases blocks
    exact ⟨fun _ hu => hu, h.left.id, h.right.id, fun _ hu no => (no hu).elim,
      fun u hu => le_antisymm (h.right.upper _ hu) (h.frontier u hu)⟩
  | step _ _ _ descend tail =>
    cases blocks with
    | cons hc level rest =>
      have d := repair h hc level rest.bound
      have post := descend d.entry.toReady (Tree.layout _ d.entry.right.node)
      have ret := resume_safe h hc rest.bound d post
      exact ret.compose (tail ret.next rest)

theorem solve_safe (run : Solve g f z) (h : Entry f) : Post f z :=
  trace_safe run h.toReady (f.K.layout h.right.node)

/-- The lexicographic descent is by lower level, remaining children,
then entry versus loop. Empty domains require no successor choice. -/
theorem trace_exists {l m} {f : Frame g l m} {cs : List (Node m)} {r}
    (h : Ready f r) (blocks : Blocks f.K.pos f.b.level f.b.side.val r cs) (test : Bool) :
    ∃ z, Trace g f test cs z := by
  classical
  by_cases nonempty : ∃ u, f.D u
  case neg => exact ⟨_, .empty (fun u hu => nonempty ⟨u, hu⟩)⟩
  cases test with
  | true =>
    by_cases left : f.lowerOK
    · exact ⟨_, .lower left⟩
    by_cases right : f.higherOK
    · exact ⟨_, .higher left right⟩
    obtain ⟨z, run⟩ := trace_exists h blocks false
    exact ⟨_, .enter left right run⟩
  | false =>
    cases blocks with
    | nil => exact ⟨_, .exhausted⟩
    | @cons c cs hc level rest =>
      have d := repair h hc level rest.bound
      have smaller : (f.child c).a.level < f.a.level := by
        change c.level < f.a.level
        have := h.levels
        omega
      obtain ⟨z, child⟩ := trace_exists d.entry.toReady (f.H.layout h.left.node) true
      have ret := resume_safe h hc rest.bound d (solve_safe child d.entry)
      obtain ⟨w, tail⟩ := trace_exists ret.next rest false
      exact ⟨w, .step nonempty child tail⟩
termination_by (f.a.level, cs.length, test.toNat)
decreasing_by
  all_goals simp_wf
  all_goals decreasing_tactic

theorem solve_exists (h : Entry f) : ∃ z, Solve g f z :=
  trace_exists h.toReady (f.K.layout h.right.node) true

end PrefixFloors.AD
