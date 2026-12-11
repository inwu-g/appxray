"""`appxray map`: the feature graph as one self-contained HTML page (no network: d3 and the data are inlined).

`export(ld)` is every number the page shows; the page computes nothing about the repo itself. `cluster_check` is the
one place clustering is used, and only to flag files for review, never to move them."""
from __future__ import annotations

import json
import posixpath
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from .check import run as check_run

FEW_MAX = 3                     # "few" = used by 2..3 features; 4+ = app-wide (the feature map's own cut)
TEMPLATE = Path(__file__).with_name("web.html")
D3 = Path(__file__).parent / "vendor" / "d3.min.js"

# ---------------------------------------------------------------- cluster check (exact definition)
# Nodes      files marked `feature` (used by 1 feature) or `few` (2..3). App-wide (4+) and shell files are left out:
#            they connect everything, so a clustering over them groups by hub, not by feature.
# Edges      any typed edge (renders, calls_hook, imports; never tests) between two such files, undirected, weight 1.
# Clusters   networkx louvain_communities(resolution=1.0, seed=0).
# Dominant   for a cluster C, count the files in C owned by each feature (marker `feature`). B dominates C when
#            B owns >= 3 files of C and at least half of C's owned files.
# Flag       a file owned by feature A is flagged when its cluster is dominated by a feature B != A. It is tagged
#            "imports cluster with B" and never moved: the feature list stays the expert's.
CHECK = {"resolution": 1.0, "seed": 0, "min_owned": 3, "min_share": 0.5}


def cluster_check(files: set, edges, owner: dict) -> tuple[dict, int]:
    """(flags {path: {feature, suggests, n, of}}, number of clusters). `owner` maps a file to its one feature."""
    import networkx as nx
    G = nx.Graph()
    G.add_nodes_from(sorted(files))
    G.add_edges_from((a, b) for a, b in edges if a in files and b in files and a != b)
    comms = nx.community.louvain_communities(G, resolution=CHECK["resolution"], seed=CHECK["seed"])
    comm_of = {p: i for i, c in enumerate(comms) for p in c}
    dominant = {}
    for i, c in enumerate(comms):
        owned = Counter(owner[p] for p in c if p in owner)
        if owned:
            (top, n), total = owned.most_common(1)[0], sum(owned.values())
            if n >= CHECK["min_owned"] and n >= CHECK["min_share"] * total:
                dominant[i] = (top, n, total)
    flags = {}
    for p, feat in sorted(owner.items()):
        d = dominant.get(comm_of.get(p))
        if d and d[0] != feat:
            flags[p] = {"feature": feat, "suggests": d[0], "n": d[1], "of": d[2]}
    return flags, len(comms)


# ---------------------------------------------------------------- export
def _folder(p: str, depth: int | None = None) -> str:
    d = posixpath.dirname(p) or "."
    return "/".join(d.split("/")[:depth]) if depth else d


def _group(paths, key) -> dict:
    out = defaultdict(list)
    for p in paths:
        out[key(p)].append(p)
    return {k: sorted(v) for k, v in sorted(out.items())}


def _source(f, fm, titles: set) -> tuple[str, bool]:
    """(where this feature came from, whether that is a fallback)."""
    if f.id.startswith("group:"):
        return ("ontology", False) if f.name in titles else ("group (config)", False)
    if any(e.framework == "manual" for sc in f.pages for e in sc.route_entries):
        return "page (config)", False
    if f.url:
        return "URL section", True
    if fm.grouping == "similarity":
        return "similar pages", True
    return "page without URL", True


def export(ld) -> dict:
    fm, st = ld.fmap, ld.settings
    names = {f.id: f.name for f in fm.features}
    cat = st.value("catalog") or []
    titles = {c.title for c in cat}
    kind = {c.title: c.type for c in cat}
    used_as = Counter(t for u in fm.uses.values() for t in u)
    desc = {c.title: c.description for c in cat}
    cat_entries = {e for c in cat for e in c.pages}
    config_entries = [e for e in (st.value("extra_pages") or []) if e not in cat_entries]

    pair_files: dict[tuple, list] = defaultdict(list)
    for p, ids in fm.used_by.items():
        if 2 <= len(ids) <= FEW_MAX:
            ids = sorted(ids)
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    pair_files[(ids[i], ids[j])].append(p)

    features = []
    for f in fm.features:
        own = [p for p, fid in fm.file_feature.items() if fid == f.id]
        shared, used, appwide = defaultdict(list), 0, 0
        for p, ids in fm.used_by.items():
            if f.id not in ids:
                continue
            used += 1
            if 2 <= len(ids) <= FEW_MAX:
                shared[" + ".join(names[x] for x in sorted(ids) if x != f.id)].append(p)
            elif len(ids) > FEW_MAX:
                appwide += 1
        source, fallback = _source(f, fm, titles)
        features.append({
            "id": f.id, "name": f.name, "url": f.url, "source": source, "fallback": fallback,
            "description": desc.get(f.name, ""), "used": used, "appwide": appwide,
            "type": kind.get(f.name, "feature"), "paths": f.paths, "anchored": f.anchored,
            "uses": {names[t]: n for t, n in fm.uses.get(f.id, {}).items()}, "used_by_features": used_as[f.id],
            "pages": [{"route": s.route, "routes": s.routes, "url": s.url, "file": s.file} for s in f.pages],
            "sections": [{"name": n, "file": p} for n, p in f.sections],
            "own": _group(own, _folder),
            "shared": {k: sorted(v) for k, v in sorted(shared.items())},
        })

    keep = {p for p, m in fm.marker.items() if m in ("feature", "few")}
    edges, seen = [], set()
    for kind in ("renders", "calls_hook", "imports"):
        m = ld.graph.matrices[kind].tocoo()
        for i, j in zip(m.row.tolist(), m.col.tolist()):
            a, b = ld.graph.paths[i], ld.graph.paths[j]
            if a != b and a in keep and b in keep and (a, b) not in seen:
                seen.add((a, b))
                edges.append([a, b, kind])
    owner = {p: names[fid] for p, fid in fm.file_feature.items()}
    flags, nclusters = cluster_check(keep, [(a, b) for a, b, _ in edges], owner)

    reach_files = sorted(set().union(*fm.reach.values(), *fm.anchor_reach.values()))
    reach_index = {f: i for i, f in enumerate(reach_files)}
    matched = {f["name"] for f in features if f["source"] == "ontology"}
    appwide_files = {p: len(ids) for p, ids in fm.used_by.items() if len(ids) > FEW_MAX}
    router = [e for e in ld.det.route_entries if e.framework != "manual"]
    head = subprocess.run(["git", "-C", str(ld.root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    return {
        "repo": Path(ld.root).name, "commit": head,
        "start": {
            "ontology": {"found": bool(cat), "files": sorted({c.file for c in cat}), "features": len(matched),
                         "unmatched": [c.name for c in cat if c.title not in matched]},
            "extra_pages": {"count": len(config_entries), "files": config_entries},
            "router": {"frameworks": [n for n, _ in ld.det.frameworks], "pages": len(router), "unresolved": len(ld.det.unresolved)},
            "grouping": fm.grouping,
        },
        "counts": dict(Counter(fm.marker.values())), "files_total": len(fm.marker),
        "ignored": [{"route": s.route, "file": s.file, "by": [{"pattern": g, "source": src} for g, src in s.ignored_by],
                     "files": sorted(p for p in ld.symbols.reach(s.starts) if fm.marker.get(p) == "ignored pages only")}
                    for s in fm.ignored],
        "features": features,
        "unresolved": [{"route": e.route, "declared_in": e.declared_in, "line": e.line, "note": e.note}
                       for e in ld.det.unresolved],
        # what each page reaches, as indexes into reach_files: lets the page recompute the map after edits
        "reach_files": reach_files,
        "reach": {pg: [reach_index[f] for f in sorted(fm.reach[pg])] for pg in sorted(fm.reach)},
        # anchors: which feature each anchored file belongs to, and what each feature's anchored files reach
        "anchored": {p: names[fid] for p, fid in sorted(fm.anchored.items())},
        "anchor_reach": {names[fid]: [reach_index[f] for f in sorted(r)] for fid, r in fm.anchor_reach.items()},
        "checks": [c.as_dict() for c in check_run(ld)],
        "links": [{"a": a, "b": b, "n": len(ps), "files": sorted(ps)} for (a, b), ps in sorted(pair_files.items())],
        "core": _group(appwide_files, lambda p: _folder(p, 3)),
        "core_users": appwide_files,
        "shell": _group(sorted(fm.shell), lambda p: _folder(p, 3)),
        "used_by": {p: sorted(names[x] for x in ids) for p, ids in fm.used_by.items()},
        "edges": edges,
        "check": {"params": CHECK, "clusters": nclusters, "files": len(keep), "edges": len(edges), "flags": flags},
    }


def _inline_json(data) -> str:
    """JSON that is safe inside <script>: no `</` can close the tag, no `<!--` can open a comment."""
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render(ld, data: dict | None = None) -> str:
    data = data or export(ld)
    html = TEMPLATE.read_text()
    html = html.replace("/*__D3__*/", D3.read_text().replace("</script", "<\\/script"))
    return html.replace("__APPXRAY_DATA__", _inline_json(data)).replace("__TITLE__", _esc(f"{data['repo']} feature map"))


def _esc(s: str) -> str:
    from html import escape
    return escape(s, quote=True)
