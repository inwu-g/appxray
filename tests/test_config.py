import tomllib

import pytest

from appxray import config as C
from appxray.cli import main
from fixtures import apps


@pytest.fixture
def repo(tmp_path):
    return apps.write_repo(tmp_path, apps.NEXT_APP)


def read(repo, name):
    return tomllib.loads((repo / ".appxray" / name).read_text())


def test_init_yes_writes_both_files(repo, capsys):
    main(["init", str(repo), "--yes"])
    det, cfg = read(repo, "detected.toml"), read(repo, "config.toml")
    assert det["framework"] == "nextjs-app" and det["evidence"]
    assert {r["route"]: r["file"] for r in det["routes"]}["/settings"] == "app/settings/page.tsx"
    assert {"route", "file", "declared_in", "line"} <= set(det["routes"][0])
    assert all({"name", "entry_points", "sections"} <= set(f) for f in det["features"])
    assert sorted(r for f in det["features"] for r in f["entry_points"]) == sorted(r["route"] for r in det["routes"])
    assert cfg == {"features": {"rename": {}}, "ignore": {"paths": []}, "entry_points": {"extra": []}}
    assert (repo / ".appxray" / ".gitignore").read_text().split() == ["out/", "cache/"]
    out = capsys.readouterr().out
    assert "nextjs-app" in out and "features" in out and "unreached" in out


def test_second_init_keeps_config_and_rewrites_detected(repo, capsys):
    main(["init", str(repo), "--yes"])
    (repo / ".appxray" / "config.toml").write_text('[features.rename]\ncart = "Checkout"\n')
    (repo / ".appxray" / "detected.toml").write_text("stale = true\n")
    main(["init", str(repo), "--yes"])
    assert read(repo, "config.toml") == {"features": {"rename": {"cart": "Checkout"}}}
    assert "stale" not in read(repo, "detected.toml")
    assert "config.toml" in capsys.readouterr().out
    (repo / ".appxray" / ".gitignore").write_text("out/\n")
    main(["init", str(repo), "--yes"])
    assert (repo / ".appxray" / ".gitignore").read_text().split() == ["out/", "cache/"]


def test_answers_are_written_to_config(repo, monkeypatch):
    answers = iter(["cart=Checkout", "app/api"])       # two questions: renames, ignored paths
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    main(["init", str(repo)])
    cfg = read(repo, "config.toml")
    assert cfg["features"]["rename"] == {"cart": "Checkout"}
    assert cfg["ignore"]["paths"] == ["app/api"]


def test_rename_and_framework_override(repo):
    (repo / ".appxray").mkdir()
    (repo / ".appxray" / "config.toml").write_text('framework = "nextjs-pages"\n[features.rename]\nsettings = "Preferences"\n')
    main(["init", str(repo), "--yes"])
    det = read(repo, "detected.toml")
    assert det["framework"] == "nextjs-pages" and det["routes"] == []         # config beats detection
    main(["init", str(repo), "--yes", "--framework", "nextjs-app"])           # the flag beats config
    det = read(repo, "detected.toml")
    assert det["framework"] == "nextjs-app"
    assert "Preferences" in [f["name"] for f in det["features"]]


def test_load_merges_with_sources(repo, capsys):
    main(["init", str(repo), "--yes"])
    (repo / ".appxray" / "config.toml").write_text('[ignore]\npaths = ["x/"]\n')
    s = C.load(repo)
    assert s.value("framework") == "nextjs-app" and s.source("framework") == "detected"
    assert s.value("ignore") == ["x/"] and s.source("ignore") == "user"
    assert s.value("rename") == {} and s.source("rename") == "default"
    (repo / ".appxray" / "config.toml").write_text('framework = "manual"\n')
    assert C.load(repo).source("framework") == "user" and C.load(repo).value("framework") == "manual"
    capsys.readouterr()
    (repo / ".appxray" / "config.toml").write_text('[ignore]\npaths = ["x/"]\n')
    main(["config", str(repo)])
    out = capsys.readouterr().out
    assert "framework" in out and "nextjs-app" in out and "detected" in out
    assert "ignore" in out and "user" in out and "default" in out


def test_toml_writer_round_trips():
    data = {"framework": 'a "b"\\c', "routes": [{"route": "/é", "file": "x.tsx", "line": 3}],
            "features": [{"name": 'Say "hi"', "entry_points": ["/a", "/b"], "sections": [{"name": "Line\nbreak", "file": "f.tsx"}]}]}
    assert tomllib.loads(C.dumps(data)) == data


def test_only_settings_that_change_the_map_exist():
    assert sorted(C.DEFAULTS) == ["catalog", "default_ignore", "entry_ignore", "extra_entry_points", "framework", "group",
                                  "ignore", "keep", "rename", "shell"]
