"""Features: groups of pages a user sees as one feature, each with named sections.

Pages are file nodes. A feature is a URL section (first URL segment, `/` = Home), unless a catalog or config group
moves a page. Every file has the list of features using it (`used_by`) and a marker (feature / few / app-wide /
shell / ignored pages only / not found); reach comes from `symbols.SymbolIndex` (imported names, not whole files).

Anchors (`paths` in the catalog, `features.paths` in config) give a feature files directly: a file under a feature's
path belongs to it, however many pages use it, and the feature also uses what its anchored files reach. A page's reach
stops at anchored files (it uses the anchor, not what is behind it), so a file that only one feature's pages and
anchors lead to joins that feature: embedded components grow with the feature that owns them. A feature may have
anchors and no page (a capability). Page files themselves are never anchored: a page follows its route.

With no URL anywhere, pages are grouped by similarity. Each page starts as its own group. Two groups are similar
when their reachable sets, without the shared files, overlap: weighted Jaccard with weights = exclusivity
(`graph.exclusivity`). Groups are merged by agglomerative clustering (average linkage) while similarity >= 0.5.
Such a feature's id is "<main page file>#<main page route>" (main page = largest reachable set, ties by file,
route). Ownership (`file_feature`) uses ids, never names or text.

A section is the first non-shared repo component on a path of `renders` edges from a page, in depth-first render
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
    id: str                    # "<main page file>#<main page route>": stable, never derived from names or text
    name: str
    route_entries: list
    sections: list = field(default_factory=list)      # [(name, file)]
    files: dict = field(default_factory=dict)          # non-shared path -> share of the feature's pages reaching it
    pages: list = field(default_factory=list)        # the Pages of this feature
    url: str | None = None                             # the URL section ("/settings"), None for a feature without one
    paths: list = field(default_factory=list)          # anchor globs
    anchored: list = field(default_factory=list)       # files its anchors claim


@dataclass
class Page:
    """One page = one file node. All routes that register the file are kept; the first in sort order is primary."""
    file: str                  # node path
    route: str                 # primary route
    routes: list               # all routes, sorted
    route_entries: list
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
    pages: list = field(default_factory=list)
    ignored: list = field(default_factory=list)
    used_by: dict = field(default_factory=dict)         # file -> sorted ids of the features using it
    marker: dict = field(default_factory=dict)          # file -> feature / few / app-wide / shell / ignored pages only / not found
    shell: set = field(default_factory=set)
    shell_reach: set = field(default_factory=set)       # everything the shell roots reach, before pages' files are removed
    shell_roots: list = field(default_factory=list)
    ignored_only: set = field(default_factory=set)
    grouping: str = "url"                               # "url", or "similarity" when the app has no URLs at all
    reach: dict = field(default_factory=dict)           # page file -> files it reaches (stopping at anchored files)
    anchored: dict = field(default_factory=dict)        # file -> id of the feature whose anchor claims it
    anchor_reach: dict = field(default_factory=dict)    # feature id -> files its anchored files reach
    uses: dict = field(default_factory=dict)            # feature id -> {id of a feature whose anchored files it uses: n}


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


def anchor_match(glob: str, path: str) -> bool:
    """A folder (`src/telemetry`, `src/telemetry/`) or file matches itself and everything under it; a glob matches as
    fnmatch, and so does everything under what it matches."""
    g = glob.strip().lstrip("./").rstrip("/")
    if not g:
        return False
    if not any(c in g for c in "*?["):
        return path == g or path.startswith(g + "/")
    return fnmatch.fnmatchcase(path, g) or fnmatch.fnmatchcase(path, g + "/*")


def _anchored(paths, anchors: dict, exclude: set) -> dict:
    """{node: feature name} for the nodes an anchor glob matches (the longest glob wins), minus `exclude`."""
    out = {}
    for p in paths:
        if p in exclude or _TEST_PATH.search(p):
            continue
        hits = [(len(g), g) for g in anchors if anchor_match(g, p)]
        if hits:
            out[p] = anchors[max(hits)[1]]
    return out


def _matches(globs, *names) -> bool:
    return any(fnmatch.fnmatchcase(n, g) for g in globs for n in names if n)


def _url_of(e, urls: dict) -> str | None:
    """The URL of a page: its route for file-based adapters and React Router; the map's URL for React Navigation."""
    if e.framework in ("nextjs-app", "nextjs-pages", "expo-router", "remix", "react-router", "grafana-routes"):
        return e.route if e.route.startswith("/") else None
    if e.framework == "react-navigation":
        return urls.get(e.route)
    return None


def _url_segment(url: str) -> str:
    seg = next((x for x in url.split("/") if x), "")
    return seg


def _page_name(sc) -> str:
    """Name of a feature made of one page with no URL: its route, else the file stem (a manual entry has no route)."""
    e = next((e for e in sc.route_entries if e.route == sc.route), sc.route_entries[0])
    return sc.route if e.framework != "manual" and sc.route.strip() else _stem(sc.file)


def _group_pages(pages, group, graph, reach) -> tuple[list, str]:
    """([(id, name, url, [pages])], "url" | "similarity"). A feature is the first URL segment (`/` = Home); a page with no
    URL is its own feature (id = its file); `group` ({glob: name}, longest glob wins) moves pages. With no URL anywhere the
    similarity grouping is used for the pages a group did not move."""
    group = group or {}

    def moved(sc):
        hits = [(len(g), g) for g in group for n in (*sc.routes, sc.url) if n and fnmatch.fnmatchcase(n, g)]
        return group[max(hits)[1]] if hits else None

    buckets: dict[str, tuple] = {}
    rest = []
    for sc in pages:
        g = moved(sc)
        if g is not None:
            buckets.setdefault(f"group:{g}", (g, None, []))[2].append(sc)
        elif sc.url is not None:
            seg = _url_segment(sc.url)
            buckets.setdefault("/" + seg, ("Home" if not seg else seg, "/" + seg, []))[2].append(sc)
        else:
            rest.append(sc)
    mode = "url"
    if rest and not any(sc.url for sc in pages):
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
            buckets[f"{main.file}#{main.route}"] = (_page_name(main), None, members)
    else:
        for sc in rest:
            buckets[sc.file] = (_page_name(sc), None, [sc])
    out = [(fid, name, url, sorted(members, key=lambda s: s.file)) for fid, (name, url, members) in buckets.items()]
    names = [n for _, n, _, _ in out]
    out = [(fid, f"{n} ({fid})" if names.count(n) > 1 else n, u, m) for fid, n, u, m in out]
    return sorted(out), mode


def _ignored_by(eps, routes, url_of, ignore, default_ignore, claimed) -> list:
    """Why a page is dropped: [(pattern, source)], or [] to keep it. Every route must match a pattern. The user's `ignore`
    always counts; a default pattern does not count for a page the user claimed (a listed page, or a route or URL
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


def build_feature_map(files, graph, route_entries, symbols, rename: dict | None = None, group: dict | None = None,
                      shell: list | None = None, ignore: list | None = None, urls: dict | None = None,
                      default_ignore: list | None = None, keep: list | None = None, anchors: dict | None = None) -> FeatureMap:
    """Pages, features and file markers from symbol-level reach.

    pages   one per file node; routes that register the same file (and platform variants) are one page
    ignore    route/URL globs; a page is dropped when every one of its routes matches (its files can only be
              `ignored pages only`)
    default_ignore, keep
              built-in ignore globs, and the user's globs that undo them (see `_ignored_by`)
    anchors   {path glob: feature name}: files that belong to that feature (see the module doc)
    shell     files that start the app; replaces the detected roots (index, App, src/index, src/main, src/App, and the
              root layout/template/loading/error/not-found of a Next app router)
    markers   feature (used by 1 feature) / few (2-3) / app-wide (4+) / shell (reached from a root, no page uses it)
              / ignored pages only / not found"""
    claimed = [*(keep or []), *(group or {})]
    ignore, rename = ignore or [], {k.lower(): v for k, v in (rename or {}).items()}
    routers = {graph.node(p) for p in router_files(route_entries)}
    by_file: dict[str, list] = {}
    for e in route_entries:
        if e.file is None or graph.node(e.file) in routers:
            continue
        by_file.setdefault(graph.node(e.file), []).append(e)

    base = next_app_base(route_entries)
    layouts = next_layout_files(graph.paths, base) if base else {}
    def nested(file):
        out, d = [], posixpath.dirname(file)
        while base and d.startswith(base + "/"):
            out += [graph.node(x) for x in layouts.get(d, [])]
            d = posixpath.dirname(d)
        return out

    pages, ignored = [], []
    for node in sorted(by_file):
        eps = sorted(by_file[node], key=lambda e: (e.route, e.line))
        routes = sorted({e.route for e in eps})
        url_of = {e.route: _url_of(e, urls or {}) for e in reversed(eps)}
        url = next((url_of[r] for r in routes if url_of[r]), None)
        sc = Page(node, routes[0], routes, eps, url, [node, *nested(node)])
        sc.ignored_by = _ignored_by(eps, routes, url_of, ignore, default_ignore or [], claimed)
        sc.ignored = bool(sc.ignored_by)
        (ignored if sc.ignored else pages).append(sc)

    roots = [graph.node(p) for p in shell] if shell else None
    if roots is None:
        roots = [graph.node(p) for p in app_roots([*graph.paths, *graph.variant_of])]
        roots += [graph.node(x) for x in layouts.get(base, [])] if base else []
    roots = list(dict.fromkeys(r for r in roots if r in graph.index))

    anchors = anchors or {}
    by_path = _anchored([*graph.paths, *graph.variant_of], anchors, {sc.file for sc in pages})
    anchored_name = {}                     # node -> feature name: the node's own path decides, else its first variant
    for p in sorted(by_path, key=lambda p: (graph.node(p) != p, p)):
        anchored_name.setdefault(graph.node(p), by_path[p])
    for sc in pages:
        anchored_name.pop(sc.file, None)
    stop = set(anchored_name)
    reach = {sc.file: symbols.reach(sc.starts, stop=stop) for sc in pages}
    ignored_reach = set().union(*(symbols.reach(sc.starts) for sc in ignored)) if ignored else set()
    shell_reach = symbols.reach(roots, stop={sc.file for sc in ignored}) if roots else set()

    grouped, mode = _group_pages(pages, group, graph, reach)
    names_before = {name for _, name, _, _ in grouped}
    for name in sorted(set(anchored_name.values()) - names_before):    # anchors with no page: a capability
        grouped.append((f"group:{name}", name, None, []))
    feats, used_by, anchor_reach, anchored = [], {}, {}, {}
    for fid, name, url, members in grouped:
        raw = name
        mine = [s.file for s in members]
        counts = Counter(f for m in mine for f in reach[m])
        keys = {name, fid, fid.strip("/"), *(r for s in members for r in s.routes), *(s.file for s in members)}
        name = next((rename[k.lower()] for k in sorted(keys) if k.lower() in rename), name)
        own_anchors = sorted(n for n, a in anchored_name.items() if a in (raw, name))
        share = {f: c / len(mine) for f, c in counts.items()}
        if own_anchors:
            anchor_reach[fid] = symbols.reach(own_anchors, stop=stop)
            share.update({f: 1.0 for f in anchor_reach[fid]})
            anchored.update({n: fid for n in own_anchors})
        feats.append(Feature(fid, name, [e for s in members for e in s.route_entries], [], dict(sorted(share.items())),
                             members, url, sorted(g for g, a in anchors.items() if a in (raw, name)), own_anchors))
        for f in share:
            used_by.setdefault(f, []).append(fid)
    uses: dict[str, dict] = {}
    for f, fid in anchored.items():        # an anchored file belongs to its feature; the others that reach it use it
        for other in used_by.get(f, []):
            if other != fid:
                uses.setdefault(other, Counter())[fid] += 1
        used_by[f] = [fid]
    uses = {k: dict(sorted(v.items())) for k, v in sorted(uses.items())}
    used_by = {f: sorted(set(v)) for f, v in sorted(used_by.items())}      # sorted: same bytes on every run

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
            marker[p] = "ignored pages only"; ignored_set.add(p)
        else:
            marker[p] = "not found"
    file_feature = {f: v[0] for f, v in used_by.items() if len(v) == 1}
    wide = {f for f, m in marker.items() if m == "app-wide"}
    by = graph.infos
    for ft in feats:
        seen = set()
        for sc in ft.pages:
            for n, p in _sections(graph, by, sc.file, wide, within=reach[sc.file]):
                if p not in seen:
                    seen.add(p); ft.sections.append((n, p))
    feats.sort(key=lambda f: (-len(f.pages), f.id))
    return FeatureMap(feats, file_feature, {f for f, m in marker.items() if m in ("few", "app-wide")},
                      sorted(f for f, m in marker.items() if m == "not found"), pages, ignored, used_by, marker,
                      shell_set, shell_reach, roots, ignored_set, mode, reach, anchored,
                      {k: anchor_reach[k] for k in sorted(anchor_reach)}, uses)


def _first_string(info, kinds) -> str | None:
    if info is None:
        return None
    for text, _, kind in info.strings:                  # sorted by line
        if kind in kinds:
            return text
    return None


def _sections(graph, by, page_file: str, shared: set, within: set | None = None) -> list[tuple[str, str]]:
    """Sections in depth-first render order: a component's children by the first line that renders them, and a
    shared wrapper's children at the wrapper's position."""
    m = graph.matrices["renders"]
    out, seen = [], {page_file}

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

    visit(page_file, 0)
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
    """Scan a repo and build its feature map. `config` is a YAML file in the `.appxray/config.yaml` format that replaces
    `<repo>/.appxray/config.yaml` (and detected.yaml is then not read). Raises
    `adapters.AmbiguousUrlMap` when two URL maps tie. `framework` overrides the configured one."""
    from pathlib import Path
    from . import config as C
    from .adapters import find_route_entries, screen_urls
    from .graph import build_graph
    from .scan_js import scan_repo
    from .symbols import build_symbols

    root = Path(root).resolve()
    st = C.load(root, config)
    files = scan_repo(root, st.value("ignore"))
    graph = build_graph(files)
    det = find_route_entries(root, framework or st.value("framework"), st.value("extra_pages"))
    urls = screen_urls(root, det.route_entries)
    sym = build_symbols(root, graph)
    fmap = build_feature_map(files, graph, det.route_entries, sym, rename=st.value("rename"), group=st.value("group"),
                             shell=st.value("shell") or None, ignore=st.value("entry_ignore"), urls=urls,
                             default_ignore=st.value("default_ignore"), keep=st.value("keep"), anchors=st.value("anchors"))
    return Loaded(root, files, graph, det, sym, fmap, st, urls)
