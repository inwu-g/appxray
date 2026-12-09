"""The walk gives the same result on every run, whatever Python's string hash seed is."""
import json
import os
import subprocess
import sys
import textwrap

from test_symbols import make

# `a` and `b` are each other's value root; both are typed by class K. Which of the two is resolved first decides whether
# the cycle guard of `_owners_for` caches an empty owner list for `a`, so `K.go` is reached or not.
FILES = {"src/k.ts": "export class K {\n  go() { return 1 }\n  other() { return 2 }\n}\n"
                     "export function b(): K { return a }\nexport const a = b()\n",
         "src/S.ts": "import {a, b} from './k'\nexport function S() { a.go(); b().other() }\n"}

SCRIPT = textwrap.dedent("""
    import json, sys
    from pathlib import Path
    sys.path.insert(0, sys.argv[2])
    from test_symbols import make
    import tempfile
    files = json.loads(sys.argv[1])
    root = Path(tempfile.mkdtemp())
    g, sym = make(root, files)
    seen, parents, edges = set(), {}, {}
    reached = sym.reach(["src/S.ts"], seen_out=seen, parents_out=parents, edges_out=edges)
    key = lambda s: f"{s[0]}#{s[1]}"
    print(json.dumps({"reached": sorted(reached), "seen": sorted(map(key, seen)),
                      "parents": sorted((key(k), key(v) if v else None) for k, v in parents.items())}))
""")


def run_with_seed(seed, tests_dir):
    env = dict(os.environ, PYTHONHASHSEED=str(seed))
    out = subprocess.run([sys.executable, "-c", SCRIPT, json.dumps(FILES), str(tests_dir)], env=env,
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_the_walk_is_identical_under_different_hash_seeds():
    tests_dir = os.path.dirname(__file__)
    results = [run_with_seed(s, tests_dir) for s in range(6)]
    assert all(r == results[0] for r in results[1:])
    assert "src/k.ts#K.go" in results[0]["seen"] and "src/k.ts#K.other" in results[0]["seen"]
