"""Check the release layout without building native code or fetching packages."""

from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

import mistune


class LinkTargets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if (tag, key) in (('a', 'href'), ('img', 'src')) and value:
                self.urls.append(value)


class NotebooksZip(unittest.TestCase):
    def check_offline_bundle(self, archive, directory):
        with ZipFile(archive) as bundle:
            bundle.extractall(directory)
        root = directory / archive.stem
        for path in root.rglob('*'):
            if path.suffix == '.md':
                sources = [path.read_text()]
            elif path.suffix == '.ipynb':
                sources = [''.join(cell['source']) for cell in json.loads(path.read_bytes())['cells']
                           if cell['cell_type'] == 'markdown']
            else:
                continue
            for source in sources:
                links = LinkTargets()
                links.feed(mistune.html(source))
                for url in links.urls:
                    link = urlsplit(url)
                    if link.scheme or link.netloc or not link.path:
                        continue
                    target = (path.parent / unquote(link.path)).resolve()
                    self.assertTrue(target.is_relative_to(root) and target.exists(), f'{path}: {url}')
        for dataset in ('keiren', 'syntcomp'):
            validate = [sys.executable, '-E', '-S', 'scripts/kt_heatmap.py', '--set', dataset, '--validate']
            subprocess.run(validate, cwd=root, check=True)
            subprocess.run([*validate, '--output', f'data/kt-heatmap/{dataset}-sym-skip-chain-scc-deep.jsonl'],
                           cwd=root, check=True)
            subprocess.run([*validate, '--output', f'data/kt-heatmap/{dataset}-zielonka.jsonl',
                            '--backends', 'zielonka', 'zielonka-sym'], cwd=root, check=True)

    def test_contents_and_rejected_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'ci').mkdir()
            script = root / 'ci/build-notebooks-zip.sh'
            shutil.copyfile(Path(__file__).resolve().parents[1] / 'ci' / script.name, script)
            notebooks = root / 'jupyter-examples'
            (notebooks / 'data/kt-heatmap').mkdir(parents=True)
            (notebooks / 'nester').mkdir()
            (notebooks / 'nester-mu/references').mkdir(parents=True)
            (notebooks / 'nester-mu/fixed-tmax-3600s.json.lock').touch()
            (notebooks / 'cabp').mkdir()
            (notebooks / 'ladder').mkdir()
            (notebooks / 'recursiveladder').mkdir()
            repo = Path(__file__).resolve().parents[1]
            heatmap = '12-kt-heatmap.ipynb'
            citations = ('src/pm_solve.c', 'src/parameter_queue.h', 'scripts/kt_heatmap.py')
            # Exercise the actual citations, including their line anchors.
            source_cells = json.loads((repo / 'jupyter-examples' / heatmap).read_bytes())['cells']
            heatmap_doc = {'cells': [c for c in source_cells if c['cell_type'] == 'markdown']}
            heatmap_readme = 'data/kt-heatmap/README.md'
            files = {'README.md': '# Notebooks\n', 'requirements.txt': 'jupyterlab\n',
                     'example.ipynb': '{}', '07-symmetric-lifting-kary-nester.ipynb': '{}',
                     '08-lexicographic-adaptive-nester.ipynb': '{}',
                     '08b-nester-mu.ipynb': '{}',
                     'nester-mu/Nester-mu-n=1.gm.bz2': 'mu-first fixture',
                     'nester-mu/plain-manifest.json': '{}',
                     'nester-mu/references/reference.winners.gz': 'winner bits',
                     'nester-mu/adaptive-3600s.json': '{}',
                     'nester-mu/README.md': '# Generation',
                     'nester-mu/run.sh': '# Collector',
                     'family_pair_plan.py': '# Witnesses',
                     '09-adaptive-cabp-swp.ipynb': json.dumps({'cells': [
                         {'cell_type': 'markdown', 'source': ['See [host sizes](../HOST-ORDER.md).\n',
                             '[Proof](../docs/host-monotonicity.md#constructing-the-embedding).\n',
                             '[Results](../keiren/results.csv).']},
                         {'cell_type': 'code', 'source': ['text = "[example](../HOST-ORDER.md)"']}]}),
                     '10-adaptive-ladder.ipynb': '{}',
                     '11-adaptive-recursiveladder.ipynb': '{}',
                     heatmap: json.dumps(heatmap_doc),
                     heatmap_readme: (repo / 'jupyter-examples' / heatmap_readme).read_text(), 'kt_maps.py': '# Heat maps',
                     'data/kt-heatmap/smoke-keiren.jsonl': '{}\n',
                     'data/kt-heatmap/smoke-syntcomp.jsonl': '{}\n',
                     'family_benchmarks.py': '# bounded streaming collector\n',
                     'cabp/manifest.json': '{}', 'cabp/results-60s.json': '{}',
                     'ladder/laddergame-100.gm.bz2': 'ladder fixture',
                     'recursiveladder/recursiveladder-100.gm.bz2': 'recursive ladder fixture',
                     'symmetric_lifting.py': '# measurement helper\n',
                     'lexicographic_nester.py': '# lexicographic experiment helper\n',
                     'nester/Nestern=1.gm.bz2': 'compressed fixture',
                     'nester/history.csv': 'game,backend\n', 'data/game.pg': '0 0 0 0;',
                     'nester/Nestern=7.gm.bz2': 'large plain fixture',
                     'nester/plain-manifest.json': '{}',
                     'nester/lexicographic-results.json': '{}',
                     'nester/lexicographic-timeouts-60s.json': '{}',
                     'nester/lexicographic-timeouts-300s.json': '{}',
                     'nester/lexicographic-results-300s.json': '{}',
                     'nester/lexicographic-symmetric-300s.json': '{}',
                     'nester/lexicographic-timeouts-600s.json': '{}',
                     'nester/lexicographic-results-600s.json': '{}',
                     'nester/lexicographic-repeat-shaving-600s.json': '{}',
                     'nester/lexicographic-results-repeat-shaving-600s.json': '{}',
                     'nester/lexicographic-simd-600s.json': '{}',
                     'nester/lexicographic-results-simd-600s.json': '{}',
                     'data/requirements.txt': '# helper data\n'}
            for name, content in files.items():
                (notebooks / name).write_text(content)
            # The release must contain the data behind a checkout symlink.
            anchor = root / 'cabp-anchor.pg'
            anchor.write_text('0 0 0 0;\n')
            (notebooks / 'cabp/anchor.pg').symlink_to('../../cabp-anchor.pg')
            files['cabp/anchor.pg'] = anchor.read_text()
            data = {'keiren/results.csv': 'archive,game,backend\nmlsolver,Nestern=1.gm,lifting\n',
                    'KEIREN.md': '# Column definitions\n',
                    'HOST-ORDER.md': '# Host sizes\n\n[Counts](experimental/host-order/sizes.csv)\n',
                    'docs/incremental-t.md': '# Technical notes\n',
                    'docs/host-monotonicity.md': '# Embedding bound\n',
                    'src/ad_lift_solve.c': '/* AD host selection */\n',
                    'src/pm_lift.c': '/* PM counter semantics */\n',
                    'scripts/incremental_t.py': '# Embedding witness\n',
                    'scripts/find_disagreements.py': '# Research helper\n',
                    'examples/README.md': '# Counterexamples\n',
                    'examples/ad-nonmonotone.pg': '0 0 0 0;\n',
                    'examples/strpm-nonmonotone.pg': '0 0 0 0;\n',
                    'examples/strpm-nonstrict-tail.pg': '0 0 0 0;\n',
                    'experimental/host-order/sizes.csv': 'h,k,t,leaves\n1,1,0,1\n',
                    'experimental/host-order/summary.json': '{}'}
            for name in (*citations, 'keiren/pgsolver-5.md', 'keiren/modelchecking-3.md',
                         'docs/research/incremental-t.json', 'src/ad_lift.c', 'src/stree.c',
                         'scripts/gen_decomp.py', 'scripts/gen_keiren.py', 'scripts/kt_provenance.py'):
                data[name] = (repo / name).read_text()
            for name, content in data.items():
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content)
            host_order = Path(__file__).resolve().parents[1] / 'scripts/gen_host_order.py'
            shutil.copyfile(host_order, root / 'scripts/gen_host_order.py')
            wheels = root / 'wheels'
            wheels.mkdir()
            names = [f'strahler-0.4-py3-none-{platform}.whl' for platform in
                     ('manylinux_2_28_x86_64', 'macosx_11_0_arm64')]
            for name in names:
                (wheels / name).write_bytes(b'wheel fixture')
            command = ['sh', str(script), '0.4', str(wheels), str(root / 'out')]
            subprocess.run(command, check=True, capture_output=True)
            prefix = 'strahler-notebooks-0.4/'
            with ZipFile(root / 'out/strahler-notebooks-0.4.zip') as bundle:
                self.assertEqual(set(bundle.namelist()),
                                 {prefix + name for name in files.keys() | data.keys()} |
                                 {prefix + 'gen_host_order.py'} | {prefix + 'wheels/' + name for name in names})
                self.assertEqual(bundle.read(prefix + 'gen_host_order.py'), host_order.read_bytes())
                for name, content in files.items():
                    if name == '09-adaptive-cabp-swp.ipynb':
                        packaged = json.loads(bundle.read(prefix + name))
                        self.assertEqual(packaged['cells'][0]['source'],
                                         ['See [host sizes](HOST-ORDER.md).\n',
                                          '[Proof](docs/host-monotonicity.md#constructing-the-embedding).\n',
                                          '[Results](keiren/results.csv).'])
                        self.assertEqual(packaged['cells'][1]['source'],
                                         ['text = "[example](../HOST-ORDER.md)"'])
                    elif name in (heatmap, heatmap_readme):
                        if name == heatmap:
                            packed = json.loads(bundle.read(prefix + name))
                            source = ''.join(''.join(c['source']) for c in packed['cells'])
                        else:
                            source = bundle.read(prefix + name).decode()
                            for report in ('pgsolver-5', 'modelchecking-3'):
                                self.assertIn(f'](../../keiren/{report}.md)', source)
                            self.assertIn('/blob/v0.4/docs/developing.md#priority-depth-and-heat-map-backfills)', source)
                        relative = '' if name == heatmap else '../../'
                        for asset in citations:
                            self.assertIn(f']({relative}{asset}#L', source)
                            self.assertNotIn(f'](../{relative}{asset}', source)
                    elif name != 'requirements.txt':
                        self.assertEqual(bundle.read(prefix + name).decode(), content)
                for name, content in data.items():
                    self.assertEqual(bundle.read(prefix + name).decode(), content)
                self.assertEqual(bundle.read(prefix + 'requirements.txt').decode(),
                                 '--find-links ./wheels\n--only-binary strahler\n'
                                 'strahler==0.4\njupyterlab\n')
            # Use the real documents, collector and journals for the offline checks.
            archive = RELEASE_ZIP
            if archive is None:
                subprocess.run(['sh', repo / 'ci' / script.name, *command[2:]], check=True)
                archive = root / 'out/strahler-notebooks-0.4.zip'
            self.check_offline_bundle(archive, root / 'extracted')
            for version in ('../escape', '0.5'):
                with self.subTest(version=version):
                    rejected = [*command[:2], version, *command[3:]]
                    self.assertNotEqual(subprocess.run(rejected, capture_output=True).returncode, 0)
            extra = wheels / 'strahler-0.4-py3-none-win_amd64.whl'
            extra.write_bytes(b'unsupported wheel fixture')
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            extra.unlink()
            (wheels / names[0]).unlink()
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)


RELEASE_ZIP = None
if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1].endswith('.zip'):
        RELEASE_ZIP = Path(sys.argv.pop(1)).resolve()
    unittest.main()
