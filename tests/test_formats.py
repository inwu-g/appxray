"""Mermaid (feature graph) and GraphML (file graph) exports."""
import xml.etree.ElementTree as ET

from appxray.cli import main
from appxray.features import load_map
from appxray.formats import graphml, mermaid
from appxray.web import export
from fixtures.apps import write_repo
from test_feature_page import APP


def test_mermaid_has_every_feature_and_link_and_marks_fallback(tmp_path):
    ld = load_map(write_repo(tmp_path, APP))
    d = export(ld)
    text = mermaid(d)
    assert text.startswith("graph LR\n")
    assert text.count('["') == len(d["features"]) and text.count("---|") == len(d["links"])
    assert "classDef fallback" in text                                   # the fixture has no ontology: all fallback


def test_graphml_is_valid_and_carries_features_and_edge_kinds(tmp_path):
    ld = load_map(write_repo(tmp_path, APP))
    d = export(ld)
    root = ET.fromstring(graphml(ld, d))
    ns = {"g": "http://graphml.graphdrawing.org/xmlns"}
    nodes = {n.find("g:data[@key='path']", ns).text: n for n in root.iter("{http://graphml.graphdrawing.org/xmlns}node")}
    feed = nodes["src/Feed.tsx"]
    assert feed.find("g:data[@key='feature']", ns).text == "Home"
    assert nodes["app/settings/page.tsx"].find("g:data[@key='page']", ns).text == "true"
    kinds = {e.find("g:data[@key='kind']", ns).text for e in root.iter("{http://graphml.graphdrawing.org/xmlns}edge")}
    assert "renders" in kinds


def test_map_command_writes_both(tmp_path):
    r = write_repo(tmp_path, APP)
    assert main(["map", str(r), "--mermaid", str(tmp_path / "m.mmd"), "--graphml", str(tmp_path / "g.graphml")]) == 0
    assert (tmp_path / "m.mmd").read_text().startswith("graph LR") and "<graphml" in (tmp_path / "g.graphml").read_text()
