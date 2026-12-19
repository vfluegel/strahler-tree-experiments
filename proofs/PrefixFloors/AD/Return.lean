import PrefixFloors.AD.Descent

namespace PrefixFloors.AD
open Std

variable {g : Game n} {f : Frame g l m} {c : Node m} {z : Answer g m l}

/-- The Q-attractor is computed in the suspended caller's domain.
The returned separator is its target, even on a partial host. -/
noncomputable def Frame.resume (f : Frame g l m) (c : Node m) (z : Answer g m l) :
    Frame g l m :=
  let side := Attr g f.q f.D z.sep
  { f with D := Rest g f.q f.D z.sep
           x := raise g side z.y f.a.side
           y := move g f.K f.D z.x c.side side }

structure Return (f : Frame g l m) (c : Node m) (z : Answer g m l) : Prop where
  left : Change g f.p f.H f.D f.a f.x (f.resume c z).x
  right : Change g f.q f.K f.D f.b f.y (f.resume c z).y
  next : Ready (f.resume c z) (c.side.val + 1)
  removed : ∀ u, Attr g f.q f.D z.sep u → (f.resume c z).x u = f.a.side

/-- At the recursive return every vertex still strictly below the
child cut in the global least labelling belongs to the separator. -/
theorem separator_target (d : Descent f c) (post : Post (f.child c) z)
    (u) (hd : f.D u) (lt : cold g f.q f.K u < c.side) : z.sep u := by
  have inChild : (f.child c).D u := by
    apply Classical.byContradiction
    intro no
    exact not_le_of_gt lt (le_trans (d.excluded u hd no) (d.right.below u))
  apply Classical.byContradiction
  intro no
  exact not_le_of_gt lt (le_trans (le_of_eq (post.outside u inChild no).symm)
    (post.left.below u))

theorem resume_safe (h : Ready f c.head.val) (hc : f.K.Has c) (lt : c.side < f.b.side)
    (d : Descent f c) (post : Post (f.child c) z) : Return f c z := by
  have x := d.left.then_sub post.right d.trap.sub (le_refl _)
  have y := d.right.then_sub post.left d.trap.sub (le_of_lt lt)
  have a := h.left.after x
  have b := h.right.after y
  have side (u) (_ : f.D u) (hu : z.sep u) : f.a.side ≤ cold g f.p f.H u :=
    le_trans (le_of_eq (post.inside u hu).symm) (x.below u)
  have left := a.set a.node (le_refl _) a.lower (fun _ hu => hu.domain)
    (fun _ hu => a.window.exclude_attr (Ne.symm h.opp) h.total side hu)
  have lazy := f.K.atSide hc (lt_of_lt_of_le lt (le_top _))
  have right := b.move lazy lt (separator_target d post)
  have trap := rest_trap h.total f.q z.sep
  have removed (u) (hu : Attr g f.q f.D z.sep u) : (f.resume c z).x u = f.a.side :=
    raise_to hu (a.upper _ hu.domain)
  have lower := (a.after left).restrict a.node (le_refl _) trap.sub
    (fun u hu => ⟨(a.after left).lower _ hu.1, left.cap _ hu.1⟩)
    (fun u hd no => le_of_eq (removed u (Classical.byContradiction
      fun out => no ⟨hd, out⟩)).symm)
  refine ⟨x.trans left, y.trans right, ⟨h.opp, h.parity, h.levels, trap.total,
    lower, (b.after right).trap trap, ?_⟩, removed⟩
  intro u hu
  have no : ¬ z.sep u := fun hs => hu.2 (.base hu.1 hs)
  have le : c.side ≤ z.x u := by
    by_cases inside : (f.child c).D u
    · exact le_of_eq (post.outside u inside no).symm
    · exact le_trans (d.excluded u hu.1 inside) (post.left.inc u)
  exact move_past hu.1 hu.2 le (lt_of_lt_of_le lt (le_top _))

theorem Return.compose (ret : Return f c z) {w : Answer g l m}
    (tail : Post (f.resume c z) w) : Post f w := by
  have sub (u) (hu : (f.resume c z).D u) : f.D u := hu.1
  refine ⟨fun u hu => sub _ (tail.sub u hu), ret.left.then_sub tail.left sub (le_refl _),
    ret.right.then_sub tail.right sub (le_refl _), ?_, tail.inside⟩
  intro u hd no
  by_cases side : Attr g f.q f.D z.sep u
  · exact (tail.left.off u (fun hu => hu.2 side)).trans (ret.removed u side)
  · exact tail.outside u ⟨hd, side⟩ no

end PrefixFloors.AD
