#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

export LEAN_NUM_THREADS=1 LEAN_STACK_SIZE_KB=2048 LEAN_MAIN_USE_THREAD=0
export PATH="$HOME/.elan/bin:$PATH"

# Build the independent branches serially before their common importer.
for module in Leaves Floors Worklist Attractor AD.Tree AD.Export AD.Symmetric; do
  lake --rehash build "PrefixFloors.$module"
done

# Check and audit every project module, including any outside the root's imports.
modules=(PrefixFloors)
while IFS= read -r source; do
  module=${source%.lean}
  modules+=("${module//\//.}")
done < <(find PrefixFloors -type f -name '*.lean' | LC_ALL=C sort)
for module in "${modules[@]}"; do
  lake --rehash build "$module"
done
lake env lean -j1 -s2048 -DElab.async=false -DwarningAsError=true \
  --run AuditAxioms.lean "${modules[@]}"
