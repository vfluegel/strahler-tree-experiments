import Lean.CoreM
import Lean.Util.CollectAxioms

open Lean

def allowed := #[``propext, ``Classical.choice, ``Quot.sound]

-- Select by defining module, so private and generated declarations count too.
def auditAxioms (modules : Array Name) : CoreM (Nat × NameSet) := do
  let env ← getEnv
  let mut checked := 0
  let mut used : NameSet := {}
  for (name, _) in env.constants do
    if let some idx := env.getModuleIdxFor? name then
      if modules.contains env.header.moduleNames[idx]! then
        checked := checked + 1
        for ax in ← collectAxioms name do
          unless allowed.contains ax do
            throwError "{name} depends on forbidden axiom {ax}"
          used := used.insert ax
  return (checked, used)

def main (args : List String) : IO Unit := do
  if args.isEmpty then
    throw <| IO.userError "usage: lean --run AuditAxioms.lean MODULE ..."
  initSearchPath (← findSysroot)
  let modules := args.toArray.map String.toName
  unsafe enableInitializersExecution
  let env ← importModules (modules.map fun name => { module := name }) {} (loadExts := true) (level := .private)
  let (count, used) ← (auditAxioms modules).toIO' { fileName := "<axiom audit>", fileMap := default } { env }
  if count == 0 then throw <| IO.userError "no project declarations audited"
  IO.println s!"Audited {count} declarations in {modules.size} modules"
  IO.println s!"Axioms used: {String.intercalate ", " ((allowed.filter used.contains).toList.map toString)}"
