"""Features: groups of screens a user sees as one feature, each with named sections.

Screens are file nodes. A feature is a URL section (first URL segment, `/` = Home), unless a catalog or config group
moves a screen. Every file has the list of features using it (`used_by`) and a marker (feature / few / app-wide /
shell / ignored screens only / not found); reach comes from `symbols.SymbolIndex` (imported names, not whole files).

With no URL anywhere, screens are grouped by similarity. Each screen starts as its own group. Two groups are similar
when their reachable sets, without the shared files, overlap: weighted Jaccard with weights = exclusivity
(`graph.exclusivity`). Groups are merged by agglomerative clustering (average linkage) while similarity >= 0.5.
Such a feature's id is "<main screen file>#<main screen route>" (main screen = largest reachable set, ties by file,
route). Ownership (`file_feature`) uses ids, never names or text.

A section is the first non-shared repo component on a path of `renders` edges from a screen, in depth-first render
order; shared wrappers (e.g. a `Layout`) are passed through at their position."""
from __future__ import annotations

import fnmatch
import posixpath
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform

from .adapters import _TEST_PATH, app_roots, next_app_base, next_layout_files
from .graph import exclusivity, router_files, shared as shared_files

MERGE_SIMILARITY = 0.5          # merge groups while their similarity is at least this; not a user setting
MAX_SECTION_DEPTH = 6
_SECTION_KINDS = ("prop", "jsx_text", "i18n")


@dataclass
class Feature:
    id: str                    # "<main screen file>#<main screen route>": stable, never derived from names or text
    name: str
    entry_points: list
    sections: list = field(default_factory=list)      # [(name, file)]
    files: dict = field(default_factory=dict)          # non-shared path -> share of the feature's entry points reaching it
    screens: list = field(default_factory=list)        # the Screens of this feature
    url: str | None = None                             # the URL section ("/settings"), None for a feature without one


@dataclass
class Screen:
    """One screen = one file node. All routes that register the file are kept; the first in sort order is primary."""
    file: str                  # node path
    route: str                 # primary route
    routes: list               # all routes, sorted
    entry_points: list
    url: str | None = None
    starts: list = field(default_factory=list)         # the file, plus the nested Next layouts above it
    ignored: bool = False
    ignored_by: list = field(default_factory=list)    # [(pattern, "default" | "config")] when ignored


@dataclass
class FeatureMap:
    features: list
    file_feature: dict          # reached path -> feature id, only for files used by exactly one feature
    shared: set
    unreached: list
    screens: list = field(default_factory=list)
    ignored: list = field(default_factory=list)
    used_by: dict = field(default_factory=dict)         # file -> sorted ids of the features using it
    marker: dict = field(default_factory=dict)          # file -> feature / few / app-wide / shell / ignored screens only / not found
    shell: set = field(default_factory=set)
    shell_reach: set = field(default_factory=set)       # everything the shell roots reach, before screens' files are removed
    shell_roots: list = field(default_factory=list)
    ignored_only: set = field(default_factory=set)
    grouping: str = "url"                               # "url", or "similarity" when the app has no URLs at all
    reach: dict = field(default_factory=dict)           # screen file -> files it reaches


def _stem(path: str) -> str:
    p = PurePosixPath(path)
    return p.parent.name if p.stem == "index" and p.parent.name else p.stem


def _similarity(reach_sets, weights) -> np.ndarray:
    n = len(reach_sets)
    cols = sorted({f for s in reach_sets for f in s})
    pos = {f: i for i, f in enumerate(cols)}
    m = np.zeros((n, len(cols)))
    for i, s in enumerate(reach_sets):
        for f in s:
            m[i, pos[f]] = weights[f]
    member = (m > 0).astype(float)
    inter = m @ member.T            # one weight per file, so this is the weight of the files both groups reach
    total = m.sum(axis=1)
    union = total[:, None] + total[None, :] - inter
    with np.errstate(divide="ignore", invalid="ignore"):
        sim = np.where(union > 0, inter / union, 0.0)
    np.fill_diagonal(sim, 1.0)
    return sim


def _cluster(sim: np.ndarray) -> list[int]:
    n = len(sim)
    if n < 2:
        return [1] * n
    dist = np.clip(1.0 - sim, 0.0, None)
    np.fill_diagonal(dist, 0.0)
    z = linkage(squareform(dist, checks=False), method="average")
    return list(fcluster(z, t=1.0 - MERGE_SIMILARITY, criterion="distance"))


def _matches(globs, *names) -> bool:
    return any(fnmatch.fnmatchcase(n, g) for g in globs for n in names if n)


def _url_of(e, urls: dict) -> str | None:
    """The URL of an entry point: its route for file-based adapters and React Router; the map's URL for React Navigation."""
    if e.framework in ("nextjs-app", "nextjs-pages", "expo-router", "remix", "react-router", "grafana-routes"):
        return e.route if e.route.startswith("/") else None
    if e.framework == "react-navigation":
        return urls.get(e.route)
    return None


def _url_segment(url: str) -> str:
    seg = next((x for x in url.split("/") if x), "")
    return seg


def _screen_name(sc) -> str:
    """Name of a feature made of one screen with no URL: its route, else the file stem (a manual entry has no route)."""
    e = next((e for e in sc.entry_points if e.route == sc.route), sc.entry_points[0])
    return sc.route if e.framework != "manual" and sc.route.strip() else _stem(sc.file)


def _group_screens(screens, group, graph, reach) -> tuple[list, str]:
    """([(id, name, url, [screens])], "url" | "similarity"). A feature is the first URL segment (`/` = Home); a screen with no
    URL is its own feature (id = its file); `group` ({glob: name}, longest glob wins) moves screens. With no URL anywhere the
    similarity grouping is used for the screens a group did not move."""
    group = group or {}

    def moved(sc):
        hits = [(len(g), g) for g in group for n in (*sc.routes, sc.url) if n and fnmatch.fnmatchcase(n, g)]
        return group[max(hits)[1]] if hits else None

    buckets: dict[str, tuple] = {}
    rest = []
    for sc in screens:
        g = moved(sc)
        if g is not None:
            buckets.setdefault(f"group:{g}", (g, None, []))[2].append(sc)
        elif sc.url is not None:
            seg = _url_segment(sc.url)
            buckets.setdefault("/" + seg, ("Home" if not seg else seg, "/" + seg, []))[2].append(sc)
        else:
            rest.append(sc)
    mode = "url"
    if rest and not any(sc.url for sc in screens):
        mode = "similarity"
        sh = shared_files({sc.file: reach[sc.file] for sc in rest}) if rest else set()
        ex = exclusivity({sc.file: reach[sc.file] for sc in rest}) if rest else {}
        own = [{f for f in reach[sc.file] if f not in sh} for sc in rest]
        labels = _cluster(_similarity(own, ex))
        by_label: dict[int, list] = {}
        for sc, lab in zip(rest, labels):
            by_label.setdefault(lab, []).append(sc)
        for members in by_label.values():
            main = min(members, key=lambda s: (-len(reach[s.file]), s.file, s.route))
            buckets[f"{main.file}#{main.route}"] = (_screen_name(main), None, members)
    else:
        for sc in rest:
            buckets[sc.file] = (_screen_name(sc), None, [sc])
    out = [(fid, name, url, sorted(members, key=lambda s: s.file)) for fid, (name, url, members) in buckets.items()]
    names = [n for _, n, _, _ in out]
    out = [(fid, f"{n} ({fid})" if names.count(n) > 1 else n, u, m) for fid, n, u, m in out]
    return sorted(out), mode


def _ignored_by(eps, routes, url_of, ignore, default_ignore, claimed) -> list:
    """Why a screen is dropped: [(pattern, source)], or [] to keep it. Every route must match a pattern. The user's `ignore`
    always counts; a default pattern does not count for a screen the user claimed (a listed entry point, or a route or URL
    matching `keep` or a group)."""
    claimed = any(e.framework == "manual" for e in eps) or any(_matches(claimed, r, url_of[r]) for r in routes)
    why = []
    for r in routes:
        hit = next(((g, "config") for g in ignore if _matches([g], r, url_of[r])), None)
        if hit is None and not claimed:
            hit = next(((g, "default") for g in default_ignore if _matches([g], r, url_of[r])), None)
        if hit is None:
            return []
        why.append(hit)
    return sorted(set(why))


def build_feature_map(files, graph, entry_points, symbols, rename: dict | None = None, group: dict | None = None,
                      shell: list | None = None, ignore: list | None = None, urls: dict | None = None,
                      default_ignore: list | None = None, keep: list | None = None) -> FeatureMap:
    """Screens, features and file markers from symbol-level reach.

    screens   one per file node; routes that register the same file (and platform variants) are one screen
    ignore    route/URL globs; a screen is dropped when every one of its routes matches (its files can only be
              `ignored screens only`)
    default_ignore, keep
              built-in ignore globs, and the user's globs that undo them (see `_ignored_by`)
    shell     files that start the app; replaces the detected roots (index, App, src/index, src/main, src/App, and the
              root layout/template/loading/error/not-found of a Next app router)
    markers   feature (used by 1 feature) / few (2-3) / app-wide (4+) / shell (reached from a root, no screen uses it)
              / ignored screens only / not found"""
    claimed = [*(keep or []), *(group or {})]
    ignore, rename = ignore or [], {k.lower(): v for k, v in (rename or {}).items()}
    routers = {graph.node(p) for p in router_files(entry_points)}
    by_file: dict[str, list] = {}
    for e in entry_points:
        if e.file is None or graph.node(e.file) in routers:
            continue
        by_file.setdefault(graph.node(e.file), []).append(e)

    base = next_app_base(entry_points)
    layouts = next_layout_files(graph.paths, base) if base else {}
    def nested(file):
        out, d = [], posixpath.dirname(file)
        while base and d.startswith(base + "/"):
            out += [graph.node(x) for x in layouts.get(d, [])]
            d = posixpath.dirname(d)
        return out

    screens, ignored = [], []
    for node in sorted(by_file):
        eps = sorted(by_file[node], key=lambda e: (e.route, e.line))
        routes = sorted({e.route for e in eps})
        url_of = {e.route: _url_of(e, urls or {}) for e in reversed(eps)}
        url = next((url_of[r] for r in routes if url_of[r]), None)
        sc = Screen(node, routes[0], routes, eps, url, [node, *nested(node)])
        sc.ignored_by = _ignored_by(eps, routes, url_of, ignore, default_ignore or [], claimed)
        sc.ignored = bool(sc.ignored_by)
        (ignored if sc.ignored else screens).append(sc)

    roots = [graph.node(p) for p in shell] if shell else None
    if roots is None:
        roots = [graph.node(p) for p in app_roots([*graph.paths, *graph.variant_of])]
        roots += [graph.node(x) for x in layouts.get(base, [])] if base else []
    roots = list(dict.fromkeys(r for r in roots if r in graph.index))

    reach = {sc.file: symbols.reach(sc.starts) for sc in screens}
    ignored_reach = set().union(*(symbols.reach(sc.starts) for sc in ignored)) if ignored else set()
    shell_reach = symbols.reach(roots, stop={sc.file for sc in ignored}) if roots else set()

    grouped, mode = _group_screens(screens, group, graph, reach)
    feats, used_by = [], {}
    for fid, name, url, members in grouped:
        mine = [s.file for s in members]
        counts = Counter(f for m in mine for f in reach[m])
        keys = {name, fid, fid.strip("/"), *(r for s in members for r in s.routes), *(s.file for s in members)}
        name = next((rename[k.lower()] for k in sorted(keys) if k.lower() in rename), name)
        feats.append(Feature(fid, name, [e for s in members for e in s.entry_points], [],
                             {f: c / len(mine) for f, c in sorted(counts.items())}, members, url))
        for f in counts:
            used_by.setdefault(f, []).append(fid)
    used_by = {f: sorted(v) for f, v in sorted(used_by.items())}      # sorted: same bytes on every run

    marker, shell_set, ignored_set = {}, set(), set()
    for p in graph.paths:
        if _TEST_PATH.search(p):
            continue
        n = len(used_by.get(p, []))
        if n:
            marker[p] = "feature" if n == 1 else "few" if n <= 3 else "app-wide"
        elif p in shell_reach and p not in {sc.file for sc in ignored}:
            marker[p] = "shell"; shell_set.add(p)
        elif p in ignored_reach:
            marker[p] = "ignored screens only"; ignored_set.add(p)
        else:
            marker[p] = "not found"
    file_feature = {f: v[0] for f, v in used_by.items() if len(v) == 1}
    wide = {f for f, m in marker.items() if m == "app-wide"}
    by = graph.infos
    for ft in feats:
        seen = set()
        for sc in ft.screens:
            for n, p in _sections(graph, by, sc.file, wide, within=reach[sc.file]):
                if p not in seen:
                    seen.add(p); ft.sections.append((n, p))
    feats.sort(key=lambda f: (-len(f.screens), f.id))
    return FeatureMap(feats, file_feature, {f for f, m in marker.items() if m in ("few", "app-wide")},
                      sorted(f for f, m in marker.items() if m == "not found"), screens, ignored, used_by, marker,
                      shell_set, shell_reach, roots, ignored_set, mode, reach)


def _first_string(info, kinds) -> str | None:
    if info is None:
        return None
    for text, _, kind in info.strings:                  # sorted by line
        if kind in kinds:
            return text
    return None


def _sections(graph, by, screen_file: str, shared: set, within: set | None = None) -> list[tuple[str, str]]:
    """Sections in depth-first render order: a component's children by the first line that renders them, and a
    shared wrapper's children at the wrapper's position."""
    m = graph.matrices["renders"]
    out, seen = [], {screen_file}

    def visit(u: str, depth: int) -> None:
        if depth >= MAX_SECTION_DEPTH:
            return
        i = graph.index[u]
        lines = by[u].render_line if u in by else {}
        kids = [graph.paths[int(j)] for j in m.indices[m.indptr[i]:m.indptr[i + 1]]]
        for k in sorted(kids, key=lambda k: (lines.get(k, 1 << 30), k)):
            if k in seen or (within is not None and k not in within):
                continue
            seen.add(k)
            if k in shared:
                visit(k, depth + 1)                     # a wrapper: look through it, in place
            else:
                out.append(k)                           # a section; do not descend

    visit(screen_file, 0)
    return [(_first_string(by.get(p), _SECTION_KINDS) or _stem(p), p) for p in out]


@dataclass
class Loaded:
    """Everything built from a repo for the feature map."""
    root: object
    files: list
    graph: object
    det: object
    symbols: object
    fmap: FeatureMap
    settings: object
    urls: dict


def load_map(root, config=None, framework: str | None = None) -> Loaded:
    """Scan a repo and build its feature map. `config` is a TOML file in the `.appxray/config.toml` format that replaces
    `<repo>/.appxray/config.toml` (and detected.toml is then not read). Raises
    `adapters.AmbiguousUrlMap` when two URL maps tie. `framework` overrides the configured one."""
    from pathlib import Path
    from . import config as C
    from .adapters import find_entry_points, screen_urls
    from .graph import build_graph
    from .scan_js import scan_repo
    from .symbols import build_symbols

    root = Path(root).resolve()
    st = C.load(root, config)
    files = scan_repo(root, st.value("ignore"))
    graph = build_graph(files)
    det = find_entry_points(root, framework or st.value("framework"), st.value("extra_entry_points"))
    urls = screen_urls(root, det.entry_points)
    sym = build_symbols(root, graph)
    fmap = build_feature_map(files, graph, det.entry_points, sym, rename=st.value("rename"), group=st.value("group"),
                             shell=st.value("shell") or None, ignore=st.value("entry_ignore"), urls=urls,
                             default_ignore=st.value("default_ignore"), keep=st.value("keep"))
    return Loaded(root, files, graph, det, sym, fmap, st, urls)
