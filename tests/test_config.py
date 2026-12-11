import pytest
import yaml

from appxray import config as C
from appxray.cli import main
from fixtures import apps


@pytest.fixture
def repo(tmp_path):
    return apps.write_repo(tmp_path, apps.NEXT_APP)


def read(repo, name):
    return yaml.safe_load((repo / ".appxray" / name).read_text())


def test_init_yes_writes_both_files(repo, capsys):
    main(["init", str(repo), "--yes"])
    det, cfg = read(repo, "detected.yaml"), read(repo, "config.yaml")
    assert det["framework"] == "nextjs-app" and det["evidence"]
    assert {r["route"]: r["file"] for r in det["routes"]}["/settings"] == "app/settings/page.tsx"
    assert {"route", "file", "declared_in", "line"} <= set(det["routes"][0])
    assert all({"name", "routes", "sections"} <= set(f) for f in det["features"])
    assert sorted(r for f in det["features"] for r in f["routes"]) == sorted(r["route"] for r in det["routes"])
    assert cfg == {"features": {"rename": {}}, "pages": {"extra": []}, "ignore": {"paths": []}}
    assert (repo / ".appxray" / ".gitignore").read_text().split() == ["out/", "cache/"]
    out = capsys.readouterr().out
    assert "nextjs-app" in out and "features" in out and "unreached" in out


def test_second_init_keeps_config_and_rewrites_detected(repo, capsys):
    main(["init", str(repo), "--yes"])
    (repo / ".appxray" / "config.yaml").write_text('features:\n  rename: {cart: Checkout}\n')
    (repo / ".appxray" / "detected.yaml").write_text("stale: true\n")
    main(["init", str(repo), "--yes"])
    assert read(repo, "config.yaml") == {"features": {"rename": {"cart": "Checkout"}}}
    assert "stale" not in read(repo, "detected.yaml")
    assert "config.yaml" in capsys.readouterr().out
    (repo / ".appxray" / ".gitignore").write_text("out/\n")
    main(["init", str(repo), "--yes"])
    assert (repo / ".appxray" / ".gitignore").read_text().split() == ["out/", "cache/"]


def test_answers_are_written_to_config(repo, monkeypatch):
    answers = iter(["cart=Checkout", "app/api"])       # two questions: renames, ignored paths
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    main(["init", str(repo)])
    cfg = read(repo, "config.yaml")
    assert cfg["features"]["rename"] == {"cart": "Checkout"}
    assert cfg["ignore"]["paths"] == ["app/api"]


def test_rename_and_framework_override(repo):
    (repo / ".appxray").mkdir()
    (repo / ".appxray" / "config.yaml").write_text('framework: nextjs-pages\nfeatures:\n  rename: {settings: Preferences}\n')
    main(["init", str(repo), "--yes"])
    det = read(repo, "detected.yaml")
    assert det["framework"] == "nextjs-pages" and det["routes"] == []         # config beats detection
    main(["init", str(repo), "--yes", "--framework", "nextjs-app"])           # the flag beats config
    det = read(repo, "detected.yaml")
    assert det["framework"] == "nextjs-app"
    assert "Preferences" in [f["name"] for f in det["features"]]


def test_load_merges_with_sources(repo, capsys):
    main(["init", str(repo), "--yes"])
    (repo / ".appxray" / "config.yaml").write_text('ignore:\n  paths: ["x/"]\n')
    s = C.load(repo)
    assert s.value("framework") == "nextjs-app" and s.source("framework") == "detected"
    assert s.value("ignore") == ["x/"] and s.source("ignore") == "user"
    assert s.value("rename") == {} and s.source("rename") == "default"
    (repo / ".appxray" / "config.yaml").write_text('framework: manual\n')
    assert C.load(repo).source("framework") == "user" and C.load(repo).value("framework") == "manual"
    capsys.readouterr()
    (repo / ".appxray" / "config.yaml").write_text('ignore:\n  paths: ["x/"]\n')
    main(["config", str(repo)])
    out = capsys.readouterr().out
    assert "framework" in out and "nextjs-app" in out and "detected" in out
    assert "ignore" in out and "user" in out and "default" in out


def test_yaml_writer_round_trips():
    data = {"framework": 'a "b"\\c', "routes": [{"route": "/é", "file": "x.tsx", "line": 3}],
            "features": [{"name": 'Say "hi"', "routes": ["/a", "/*b"], "sections": [{"name": "Line\nbreak", "file": "f.tsx"}]}]}
    assert yaml.safe_load(C.dumps(data)) == data


def test_starter_config_is_valid_yaml_with_the_answers(repo):
    text = C._config_text("nextjs-app", {"cart": "Checkout", "*x": 'a "b"'}, ["app/api", "*gen"])
    assert yaml.safe_load(text) == {"framework": "nextjs-app", "features": {"rename": {"cart": "Checkout", "*x": 'a "b"'}},
                                    "pages": {"extra": []}, "ignore": {"paths": ["app/api", "*gen"]}}


@pytest.mark.parametrize("text, msg", [
    ("features: [a, b]\n", "`features` should hold settings"),
    ("pages:\n  extra: {a: b}\n", "pages.extra: expected a list"),
    ("features:\n  rename: [a]\n", "features.rename"),
    ("pages:\n  default_ignore: maybe\n", "default_ignore should be true or false"),
    ("entry_points:\n  extra: [a]\n", "`entry_points` is now `pages`"),
    ("framework: [unclosed\n", "not valid YAML"),
    ("- a\n- b\n", "expected settings"),
    ("pages:\n  extras: [a]\n", "unknown setting pages.extras"),
    ("featurs:\n  rename: {a: b}\n", "unknown setting featurs"),
])
def test_bad_config_names_the_file_and_the_setting(repo, text, msg, capsys):
    (repo / ".appxray").mkdir()
    (repo / ".appxray" / "config.yaml").write_text(text)
    with pytest.raises(C.ConfigError, match="config.yaml") as e:
        C.load(repo)
    assert msg in str(e.value)
    assert main(["map", str(repo)]) == 2 and msg in capsys.readouterr().err


def test_one_string_is_read_as_a_list(repo):
    (repo / ".appxray").mkdir()
    (repo / ".appxray" / "config.yaml").write_text("pages:\n  extra: app/settings/page.tsx\nshell: src/App.tsx\n")
    s = C.load(repo)
    assert s.value("extra_pages") == ["app/settings/page.tsx"] and s.value("shell") == ["src/App.tsx"]


def test_an_old_toml_config_is_not_silently_ignored(repo, capsys):
    (repo / ".appxray").mkdir()
    (repo / ".appxray" / "config.toml").write_text("[features]\n")
    assert main(["config", str(repo)]) == 2 and "config.toml" in capsys.readouterr().err


def test_only_settings_that_change_the_map_exist():
    assert sorted(C.DEFAULTS) == ["anchors", "catalog", "default_ignore", "entry_ignore", "extra_pages", "framework", "group",
                                  "ignore", "keep", "rename", "shell"]
