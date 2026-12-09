"""Typed graph over repo files, and the set of files each entry point reaches (its reachable set).

Rows are the user, columns the used file. Edge kinds:

  renders      A renders component B in JSX
  calls_hook   A imports a hook (`use[A-Z]...`) defined in B
  imports      every other resolved import of B by A (an import already counted as renders or
               calls_hook is not repeated here)
  tests        every edge out of a test file; kept apart and never followed by `reachable`

Platform variants (`List.tsx`, `List.web.tsx`, `index.native.tsx`) are one node (`Graph.node`): the unsuffixed path if
it exists, else the first variant; the node has the union of its members' edges and strings.

`exclusivity` is the inverse document frequency of a file over entry points: a file reached by every
entry point scores 0, a file reached by one scores log(E)."""
from __future__ import annotations

import math
from collections import deque
from collections import Counter
from dataclasses import dataclass, field, replace

import numpy as np
from scipy import sparse

from .adapters import _CODE_BASED, _TEST_PATH
from .fileinfo import FileInfo
from .scan_js import variant_key

KINDS = ("renders", "calls_hook", "imports")
SHARED_THRESHOLD = 0.30        # a file reached by more than this share of entry points is shared; not a user setting


@dataclass
class Graph:
    paths: list[str]                            # node paths; a platform variant group is one node
    index: dict[str, int]
    matrices: dict[str, sparse.csr_matrix]      # edge kind -> n x n, weight = how often the user uses it
    variant_of: dict[str, str] = field(default_factory=dict)    # member path -> node path (only for merged groups)
    infos: dict[str, FileInfo] = field(default_factory=dict)    # node path -> FileInfo (union of members for a group)

    def node(self, path: str) -> str:
        """The node a file belongs to: itself, or the node of its platform variant group."""
        return self.variant_of.get(path, path)

    def info(self, path: str) -> FileInfo | None:
        return self.infos.get(self.node(path))


def _merge(members: list[FileInfo], node: str) -> FileInfo:
    """One FileInfo for a platform variant group: the union of the members' edges and strings."""
    out = replace(members[0], path=node, imports=Counter(), renders=Counter(), hooks=Counter(), strings=[], render_line={})
    for m in members:
        out.imports.update(m.imports); out.renders.update(m.renders); out.hooks.update(m.hooks)
        out.strings.extend(m.strings)
        for k, line in m.render_line.items():
            out.render_line[k] = min(line, out.render_line.get(k, line))
    out.strings.sort(key=lambda x: x[1])
    return out


def build_graph(files) -> Graph:
    groups: dict[str, list] = {}
    for f in files:
        key, suffixed = variant_key(f.path)
        groups.setdefault(key, []).append(f)
    infos, variant_of = {}, {}
    for key, members in groups.items():
        if len(members) == 1 or not any(variant_key(m.path)[1] for m in members):
            for m in members:                           # not a platform group: foo.ts and foo.tsx stay two files
                infos[m.path] = m
            continue
        members = sorted(members, key=lambda m: m.path)
        bare = [m.path for m in members if not variant_key(m.path)[1]]
        node = bare[0] if bare else members[0].path
        infos[node] = _merge(members, node)
        variant_of.update({m.path: node for m in members})
    paths = [f.path for f in files if f.path in infos]
    index = {p: i for i, p in enumerate(paths)}
    rows: dict[str, tuple[list, list, list]] = {k: ([], [], []) for k in (*KINDS, "tests")}

    def norm(c):
        return {variant_of.get(k, k) for k in c}

    def add(kind, r, counter, skip=()):
        for dst, w in counter.items():
            dst = variant_of.get(dst, dst)
            if dst in index and dst not in skip and dst != paths[r]:
                rows[kind][0].append(r); rows[kind][1].append(index[dst]); rows[kind][2].append(float(w))

    for r, p in enumerate(paths):
        f = infos[p]
        if _TEST_PATH.search(f.path):
            every = {}
            for c in (f.renders, f.hooks, f.imports):
                for k, w in c.items():
                    every[k] = every.get(k, 0) + w
            add("tests", r, every)
            continue
        add("renders", r, f.renders)
        add("calls_hook", r, f.hooks, skip=norm(f.renders))
        add("imports", r, f.imports, skip=norm(f.renders) | norm(f.hooks))
    n = len(paths)
    mats = {k: sparse.csr_matrix((np.array(w), (a, b)), shape=(n, n)) for k, (a, b, w) in rows.items()}
    return Graph(paths, index, mats, variant_of, infos)


def router_files(entry_points) -> set[str]:
    """Files that declare the routes of a code-based adapter (react-navigation, react-router).
    File-based adapters have none: their `declared_in` is the page itself."""
    return {e.declared_in for e in entry_points if e.framework in _CODE_BASED}   # map to nodes with graph.node


def reachable(graph: Graph, start_paths, kinds=KINDS, stop=frozenset()) -> set[str]:
    """Breadth-first search along "uses" edges; the start files are included. `tests` is never followed.
    A file in `stop` reached from another file is included but not expanded; a start file is always expanded."""
    kinds = [k for k in kinds if k != "tests"]
    start = [graph.index[graph.node(p)] for p in start_paths if graph.node(p) in graph.index]
    stop_ids = {graph.index[graph.node(p)] for p in stop if graph.node(p) in graph.index}
    adj = [graph.matrices[k] for k in kinds]
    seen, queue = set(start), deque(start)
    while queue:
        u = queue.popleft()
        for m in adj:
            for v in m.indices[m.indptr[u]:m.indptr[u + 1]]:
                v = int(v)
                if v not in seen:
                    seen.add(v)
                    if v not in stop_ids:
                        queue.append(v)
    return {graph.paths[i] for i in seen}


def _counts(reach: dict) -> dict[str, int]:
    n: dict[str, int] = {}
    for files in reach.values():
        for f in files:
            n[f] = n.get(f, 0) + 1
    return n


def exclusivity(reach: dict) -> dict[str, float]:
    """log(E / n_f) for each reached file: E entry points, n_f of them reach the file."""
    e = len(reach)
    return {f: math.log(e / n) for f, n in _counts(reach).items()}


def shared(reach: dict, threshold: float = SHARED_THRESHOLD) -> set[str]:
    """Files reached by more than `threshold` of the entry points."""
    e = len(reach)
    return {f for f, n in _counts(reach).items() if n / e > threshold}
