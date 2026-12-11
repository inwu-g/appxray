"""The default ignore list: debug/dev/tester pages are dropped, each one tagged with the pattern, and undoable."""
from appxray.adapters import RouteEntry
from appxray.cli import main
from appxray.config import load
from appxray.features import load_map
from appxray.web import export, render
from fixtures.apps import pkg, write_repo
from test_feature_map import expo, nav, run

DEFAULTS = ["/debug", "/debug/*", "/dev", "/dev/*", "/sys/*", "*Tester", "*NotFound", "/404", "/not-found"]


def pages(routes):
    files = {f"src/s{i}.tsx": f"export const S{i} = () => <p>{i}</p>" for i in range(len(routes))}
    return files, [expo(r, f"src/s{i}.tsx") if r.startswith("/") else nav(r, f"src/s{i}.tsx") for i, r in enumerate(routes)]


def tags(fm):
    return {s.route: s.ignored_by for s in fm.ignored}


def test_default_patterns_drop_debug_pages_and_say_which_pattern(tmp_path):
    files, eps = pages(["/a", "/developers", "/debug", "/dev/x", "/sys/log", "PrefsTester", "NotFound", "/404", "/found"])
    fm = run(tmp_path, files, eps, default_ignore=DEFAULTS)
    assert sorted(s.route for s in fm.pages) == ["/a", "/developers", "/found"]
    assert tags(fm) == {"/debug": [("/debug", "default")], "/dev/x": [("/dev/*", "default")],
                        "/sys/log": [("/sys/*", "default")], "PrefsTester": [("*Tester", "default")],
                        "NotFound": [("*NotFound", "default")], "/404": [("/404", "default")]}


def test_keep_and_group_undo_a_default_match(tmp_path):
    files, eps = pages(["/a", "/dev/keys", "/sys/status"])
    fm = run(tmp_path, files, eps, default_ignore=DEFAULTS, keep=["/dev/*"], group={"/sys/*": "Status"})
    assert fm.ignored == [] and "Status" in {f.name for f in fm.features}


def test_a_listed_entry_point_is_never_default_ignored(tmp_path):
    files, eps = pages(["/a", "PrefsTester"])
    eps.append(RouteEntry("manual", "src/s1.tsx", "src/s1.tsx", "src/s1.tsx", 1))
    fm = run(tmp_path, files, eps, default_ignore=DEFAULTS)
    assert fm.ignored == []


def test_user_ignore_is_tagged_config_and_wins_over_group(tmp_path):
    files, eps = pages(["/a", "/old"])
    fm = run(tmp_path, files, eps, default_ignore=DEFAULTS, ignore=["/old"], group={"/old": "Old"})
    assert tags(fm) == {"/old": [("/old", "config")]}


APP = {"package.json": pkg("next", "react"),
       "app/page.tsx": "export default function Home() { return <p/> }",
       "app/debug/page.tsx": "import {only} from '../../src/only'\nexport default function Debug() { return <p>{only}</p> }",
       "src/only.ts": "export const only = 1"}


def test_load_map_applies_the_defaults_and_the_page_and_terminal_show_them(tmp_path, capsys):
    r = write_repo(tmp_path, APP)
    d = export(load_map(r))
    assert [f["name"] for f in d["features"]] == ["Home"]
    assert d["counts"]["ignored pages only"] == 2
    assert d["ignored"] == [{"route": "/debug", "file": "app/debug/page.tsx", "by": [{"pattern": "/debug", "source": "default"}],
                             "files": ["app/debug/page.tsx", "src/only.ts"]}]
    assert "Ignored pages" in render(load_map(r))
    assert main(["map", str(r)]) == 0
    text = capsys.readouterr().out
    assert "1 page ignored" in text and "/debug" in text and "keep" in text


def test_config_can_keep_a_page_or_turn_the_defaults_off(tmp_path):
    r = write_repo(tmp_path, APP)
    (r / ".appxray").mkdir()
    cfg = r / ".appxray" / "config.yaml"
    assert load(r).value("default_ignore") == DEFAULTS and load(r).source("default_ignore") == "default"
    cfg.write_text('pages:\n  keep: ["/debug"]\n')
    assert load_map(r).fmap.ignored == []
    cfg.write_text("pages:\n  default_ignore: false\n")
    assert load(r).value("default_ignore") == [] and load(r).source("default_ignore") == "user"
    assert load_map(r).fmap.ignored == []
