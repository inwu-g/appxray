"""`appxray check`: each ontology rule is reported with its level and rule number, naming what is wrong."""
from appxray.check import run
from appxray.cli import main
from appxray.features import load_map
from appxray.web import export
from fixtures.apps import write_repo
from test_feature_page import APP


def feature(name, routes=(), pages=(), description="x"):
    spec = ", ".join(f for f in (f"routes: {list(routes)}" if routes else "", f"pages: {list(pages)}" if pages else "") if f)
    return (f"apiVersion: appxray/v1alpha1\nkind: Feature\nmetadata: {{name: {name}, description: {description!r}}}\n"
            f"spec: {{{spec}}}\n")


def findings(tmp_path, *docs, extra=None):
    files = {**APP, **(extra or {})}
    if docs:
        files["catalog-info.yaml"] = "---\n".join(docs)
    r = write_repo(tmp_path, files)
    return [(f.level, f.rule, f.message) for f in run(load_map(r))], r


def test_no_ontology_says_everything_is_fallback(tmp_path):
    got, _ = findings(tmp_path)
    assert ("list", 6) in {(lv, rule) for lv, rule, _ in got}
    assert any("no feature is named yet" in m for _, _, m in got)
    assert not any(lv == "error" for lv, _, _ in got)


def test_a_clean_ontology_has_no_errors_and_lists_what_is_unclaimed(tmp_path):
    got, _ = findings(tmp_path, feature("account", ["/settings", "/settings/*", "/profile"]), feature("home", ["/"]))
    assert not any(lv == "error" for lv, _, _ in got)
    unclaimed = sorted(m.split()[1] for lv, rule, m in got if rule == 6)
    assert unclaimed == ["/about", "/search"]


def test_a_feature_that_matches_nothing_is_an_error(tmp_path):
    got, _ = findings(tmp_path, feature("billing", ["/billing/*"]))
    assert ("error", 3, "billing: matches no page (/billing/*)") in got


def test_two_features_claiming_one_page_is_an_error_that_names_the_winner(tmp_path):
    got, _ = findings(tmp_path, feature("account", ["/settings/*"]), feature("prefs", ["/settings/account"]))
    msg = [m for lv, rule, m in got if rule == 4]
    assert msg == ["page /settings/account is claimed by account (/settings/*), prefs (/settings/account); "
                   "prefs wins because its pattern is longest"]


def test_the_same_pattern_in_two_features_is_an_error_once(tmp_path):
    got, _ = findings(tmp_path, feature("a", ["/about"]), feature("b", ["/about"]))
    assert [m for _, rule, m in got if rule == 4] == ["pattern /about is listed in a and b; b wins because it is written later"]


def test_a_missing_page_file_is_an_error(tmp_path):
    got, _ = findings(tmp_path, feature("tools", pages=["src/Nope.tsx"]))
    assert ("error", 5, "tools: page file src/Nope.tsx does not exist (or is git-ignored)") in got


def test_a_missing_description_is_a_warning(tmp_path):
    got, _ = findings(tmp_path, feature("home", ["/"], description=""))
    assert ("warning", 8, "home: no description") in got


def test_a_feature_with_no_file_of_its_own_is_a_warning(tmp_path):
    extra = {"app/help/page.tsx": "export const Help = () => <p/>\nexport default Help",           # search renders help's page
             "app/search/page.tsx": "import {Btn} from '../../src/Btn'\nimport {Help} from '../help/page'\n"
                                    "export default () => <><Btn/><Help/></>"}
    got, _ = findings(tmp_path, feature("help", ["/help"]), extra=extra)
    assert any(lv == "warning" and rule == 1 and m.startswith("help: has no file of its own") for lv, rule, m in got)
    assert not any(rule == 1 and m.startswith("search:") for _, rule, m in got)


def test_check_command_exits_1_on_errors_and_the_map_carries_the_findings(tmp_path, capsys):
    _, r = findings(tmp_path, feature("billing", ["/billing/*"]))
    assert main(["check", str(r)]) == 1
    out = capsys.readouterr().out
    assert "errors (1)" in out and "[rule 3] billing: matches no page" in out
    assert {"level": "error", "rule": 3, "message": "billing: matches no page (/billing/*)"} in export(load_map(r))["checks"]


def test_check_command_exits_0_without_errors(tmp_path, capsys):
    _, r = findings(tmp_path, feature("home", ["/"]))
    assert main(["check", str(r)]) == 0


def test_routes_that_could_not_be_read_are_a_warning_and_shown_on_the_map(tmp_path, capsys):
    from fixtures import apps
    r = apps.write_repo(tmp_path, apps.REACT_NAVIGATION)
    got = [(f.level, f.rule, f.message) for f in run(load_map(r))]
    msg = [m for lv, rule, m in got if lv == "warning" and rule == 6]
    assert len(msg) == 1 and apps.REACT_NAVIGATION_UNRESOLVED in msg[0] and "missing from the map" in msg[0]
    assert [u["route"] for u in export(load_map(r))["unresolved"]] == [apps.REACT_NAVIGATION_UNRESOLVED]
    assert main(["map", str(r)]) == 0
    assert "WARNING: 1 route could not be read" in capsys.readouterr().out
