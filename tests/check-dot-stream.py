"""Render each DOT graph written to stdout, including partial lifting rounds."""

import re
import subprocess
import sys


dot, *command = sys.argv[1:]
stream = subprocess.check_output(command)
for graph in re.split(rb'\n(?=digraph )', stream):
    if not graph.startswith(b'digraph '):
        sys.exit('Expected a DOT graph on stdout')
    subprocess.run([dot, '-Tdot'], input=graph, stdout=subprocess.DEVNULL, check=True)
