"""`appxray map`: the feature graph as one self-contained, offline HTML page, and the cluster check behind its flags."""
import json
import os
import re
import subprocess
import sys

from appxray.cli import main
from appxray.features import load_map
from appxray.web import cluster_check, export, render
from test_feature_page import APP
from fixtures.apps import pkg, write_repo


def test_export_counts_links_edges_and_markers(tmp_path):
    d = export(load_map(write_repo(tmp_path, APP)))
    names = {f["name"] for f in d["features"]}
    assert names == {"Home", "settings", "profile", "search", "about"}
    assert d["counts"]["app-wide"] == 1                                       # Btn: used by all 5
    ids = {f["id"]: f["name"] for f in d["features"]}
    pairs = {tuple(sorted((ids[l["a"]], ids[l["b"]]))): l for l in d["links"]}
    assert set(pairs) == {("profile", "settings")}                            # Two: used by exactly these 2
    assert pairs[("profile", "settings")]["files"] == ["src/Two.tsx"]
    assert ["src/Feed.tsx", "src/feedHelper.ts", "imports"] in d["edges"] or \
           ["src/Feed.tsx", "src/feedHelper.ts", "calls_hook"] in d["edges"]
    assert any(e[0] == "app/page.tsx" and e[1] == "src/Feed.tsx" and e[2] == "renders" for e in d["edges"])
    assert all(f["fallback"] for f in d["features"])                          # no ontology, no entry points: all URL
    assert d["start"]["ontology"]["found"] is False


def test_cluster_check_flags_a_file_whose_imports_live_in_another_feature():
    a = [f"a{i}" for i in range(4)]
    b = [f"b{i}" for i in range(4)]
    edges = [(x, y) for g in (a, b) for i, x in enumerate(g) for y in g[i + 1:]]
    edges += [("stray", y) for y in b]                                        # stray: owned by A, wired into B
    owner = {**{x: "A" for x in a}, **{x: "B" for x in b}, "stray": "A"}
    flags, n = cluster_check(set(owner), edges, owner)
    assert n == 2
    assert flags == {"stray": {"feature": "A", "suggests": "B", "n": 4, "of": 5}}


def test_cluster_check_needs_a_clear_majority():
    edges = [("a0", "b0"), ("a1", "b0"), ("a0", "a1"), ("b1", "b0")]
    owner = {"a0": "A", "a1": "A", "b0": "B", "b1": "B"}                       # one cluster, 2 vs 2, under 3 owned
    flags, _ = cluster_check(set(owner), edges, owner)
    assert flags == {}


def test_page_is_offline_and_escapes_repo_text(tmp_path):
    html = render(load_map(write_repo(tmp_path, APP)))
    assert html.startswith("<!doctype html>")
    assert not re.search(r'(src|href)\s*=\s*["\']?https?:', html)          # no CDN, no web fonts: works offline
    assert "<script>alert(1)" not in html                                     # a section name from the repo
    m = re.search(r'<script id="appxray-data" type="application/json">(.*?)</script>', html, re.S)
    data = json.loads(m.group(1))
    assert {f["name"] for f in data["features"]} >= {"Home", "settings"}


def test_map_command_writes_the_page_and_says_what_it_was_built_from(tmp_path, capsys):
    r = write_repo(tmp_path, APP)
    assert main(["map", str(r)]) in (0, None)
    out = r / ".appxray" / "out" / "map.html"
    text = capsys.readouterr().out
    assert out.is_file() and str(out) in text
    assert "fallback" in text and "5 features" in text


def test_monorepo_without_a_router_at_the_root_points_at_the_app_folder(tmp_path, capsys):
    files = {"package.json": json.dumps({"name": "mono", "workspaces": ["apps/*"]}),
             **{"apps/web/" + p: s for p, s in APP.items()},
             "apps/docs/package.json": pkg("typescript")}
    r = write_repo(tmp_path, files)
    assert main(["map", str(r)]) == 1
    text = capsys.readouterr().out
    assert "apps/web" in text and "apps/docs" not in text


def test_two_runs_write_the_same_bytes(tmp_path):
    """Python orders sets differently per process (PYTHONHASHSEED); the map data must not depend on that."""
    r = write_repo(tmp_path / "app", APP)
    out = []
    for seed in ("1", "2", "3", "4"):
        j = tmp_path / f"{seed}.json"
        subprocess.run([sys.executable, "-c", "import sys; from appxray.cli import main; sys.exit(main(sys.argv[1:]))",
                        "map", str(r), "--json", str(j), "-o", str(tmp_path / f"{seed}.html")],
                       check=True, capture_output=True, env={**os.environ, "PYTHONHASHSEED": seed})
        out.append(j.read_bytes())
    assert len(set(out)) == 1


def test_reach_data_reproduces_which_features_use_each_file(tmp_path):
    """The edit mode recomputes the map in the browser from `reach`; it must give the CLI's used_by."""
    from appxray.features import load_map
    from appxray.web import export
    from fixtures.apps import write_repo
    from test_feature_page import APP
    d = export(load_map(write_repo(tmp_path, APP)))
    used = {}
    for f in d["features"]:
        for pg in f["pages"]:
            for i in d["reach"][pg["file"]]:
                used.setdefault(d["reach_files"][i], set()).add(f["name"])
    assert {k: sorted(v) for k, v in used.items()} == d["used_by"]
