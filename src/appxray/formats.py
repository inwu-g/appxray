"""The map in other tools' formats.

  mermaid   the feature graph (features and the files they share), for a README or a pull request comment, where
            GitHub draws it. Fallback features are dashed. Shared core and the shell are left out: they connect
            everything.
  graphml   the file graph for Gephi, yEd or Cytoscape: one node per file with its marker, features and whether it is
            a page; one edge per renders / calls_hook / imports link, with its kind."""
from __future__ import annotations

import re
from xml.sax.saxutils import escape, quoteattr

FEW_MAX = 3


def mermaid(data: dict) -> str:
    ids = {f["id"]: f"f{i}" for i, f in enumerate(data["features"])}
    out = ["graph LR"]
    for f in data["features"]:
        label = re.sub(r'["<>]', "", f["name"])
        out.append(f'  {ids[f["id"]]}["{label}<br/>{f["used"]} files"]')
    for l in data["links"]:
        out.append(f'  {ids[l["a"]]} ---|{l["n"]}| {ids[l["b"]]}')
    fb = [ids[f["id"]] for f in data["features"] if f["fallback"]]
    if fb:
        out.append("  classDef fallback stroke-dasharray: 5 5")
        out.append(f"  class {','.join(fb)} fallback")
    return "\n".join(out) + "\n"


def graphml(ld, data: dict) -> str:
    used_by, marker = data["used_by"], ld.fmap.marker
    pages = {s["file"] for f in data["features"] for s in f["pages"]}
    paths = sorted(set(marker) | set(used_by))
    index = {p: i for i, p in enumerate(paths)}
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
           '  <key id="path" for="node" attr.name="path" attr.type="string"/>',
           '  <key id="marker" for="node" attr.name="marker" attr.type="string"/>',
           '  <key id="features" for="node" attr.name="features" attr.type="string"/>',
           '  <key id="feature" for="node" attr.name="feature" attr.type="string"/>',
           '  <key id="page" for="node" attr.name="page" attr.type="boolean"/>',
           '  <key id="kind" for="edge" attr.name="kind" attr.type="string"/>',
           f'  <graph id={quoteattr(data["repo"])} edgedefault="directed">']
    for p in paths:
        users = used_by.get(p, [])
        one = users[0] if len(users) == 1 else ("shared core" if len(users) > FEW_MAX else "shared" if users else marker.get(p, ""))
        out.append(f'    <node id="n{index[p]}"><data key="path">{escape(p)}</data><data key="marker">{escape(marker.get(p, ""))}</data>'
                   f'<data key="features">{escape(", ".join(users))}</data><data key="feature">{escape(one)}</data>'
                   f'<data key="page">{"true" if p in pages else "false"}</data></node>')
    n = 0
    for kind in ("renders", "calls_hook", "imports"):
        m = ld.graph.matrices[kind].tocoo()
        for i, j in zip(m.row.tolist(), m.col.tolist()):
            a, b = ld.graph.paths[i], ld.graph.paths[j]
            if a != b and a in index and b in index:
                out.append(f'    <edge id="e{n}" source="n{index[a]}" target="n{index[b]}"><data key="kind">{kind}</data></edge>')
                n += 1
    out += ["  </graph>", "</graphml>"]
    return "\n".join(out) + "\n"
