#!/bin/sh
set -eu

if [ "$#" -ne 3 ]; then
    echo "Usage: $0 VERSION WHEELS_DIR OUTPUT_DIR" >&2
    exit 1
fi
repo_root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
python3 - "$repo_root" "$@" <<'PY'
from pathlib import Path
import json
import os
import re
import sys
from zipfile import ZIP_DEFLATED, ZipFile

root, version, wheels, output = sys.argv[1:]
if not re.fullmatch(r'[0-9][0-9A-Za-z._+-]*', version):
    sys.exit('Invalid version')
root, wheels, output = Path(root), Path(wheels), Path(output)
names = {f'strahler-{version}-py3-none-{platform}.whl' for platform in
         ('manylinux_2_28_x86_64', 'macosx_11_0_arm64')}
if {p.name for p in wheels.glob('*.whl')} != names:
    sys.exit(f'Expected exactly these two wheels: {sorted(names)}')
notebooks = root / 'jupyter-examples'
requirements = (notebooks / 'requirements.txt').read_text()
output.mkdir(parents=True, exist_ok=True)
name = f'strahler-notebooks-{version}'
archive = output / f'{name}.zip'
shared = ('keiren/results.csv', 'KEIREN.md', 'HOST-ORDER.md', 'docs/incremental-t.md', 'docs/host-monotonicity.md',
          'experimental/host-order/sizes.csv', 'experimental/host-order/summary.json',
          'src/ad_lift_solve.c', 'src/pm_lift.c', 'src/pm_solve.c', 'src/parameter_queue.h',
          'scripts/kt_heatmap.py',
          'scripts/incremental_t.py', 'scripts/find_disagreements.py',
          'examples/README.md', 'examples/ad-nonmonotone.pg', 'examples/strpm-nonmonotone.pg',
          'examples/strpm-nonstrict-tail.pg')


def rewrite_links(source, path):
    for asset in shared:
        checkout_link = os.path.relpath(root / asset, path.parent)
        bundle_link = os.path.relpath(notebooks / asset, path.parent)
        source = re.sub(r'\]\(' + re.escape(checkout_link) + r'(?=[)#])', '](' + bundle_link, source)
    return source


with ZipFile(archive, 'w', compression=ZIP_DEFLATED) as bundle:
    for path in sorted(notebooks.rglob('*')):
        if (path.is_file() and path != notebooks / 'requirements.txt' and
                '__pycache__' not in path.parts and not path.name.endswith('.json.lock')):
            destination = f'{name}/{path.relative_to(notebooks)}'
            if path.suffix == '.md':
                bundle.writestr(destination, rewrite_links(path.read_text(encoding='utf-8'), path))
                continue
            if path.suffix == '.ipynb':
                document = json.loads(path.read_text(encoding='utf-8'))
                changed = False
                for cell in document.get('cells', []):
                    if cell['cell_type'] != 'markdown':
                        continue
                    source = ''.join(cell['source'])
                    rewritten = rewrite_links(source, path)
                    if rewritten != source:
                        cell['source'] = (rewritten.splitlines(keepends=True)
                                          if isinstance(cell['source'], list) else rewritten)
                        changed = True
                if changed:
                    bundle.writestr(destination, json.dumps(document, indent=1, ensure_ascii=False) + '\n')
                    continue
            bundle.write(path, destination)
    for path in shared:
        bundle.write(root / path, f'{name}/{path}')
    # Offline fixed-pair validation imports this module to replay adaptive shaving.
    bundle.write(root / 'scripts/gen_host_order.py', f'{name}/gen_host_order.py')
    bundle.writestr(f'{name}/requirements.txt',
                    f'--find-links ./wheels\n--only-binary strahler\n'
                    f'strahler=={version}\n{requirements}')
    for wheel in sorted(names):
        bundle.write(wheels / wheel, f'{name}/wheels/{wheel}')
print(archive)
PY
