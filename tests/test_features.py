import subprocess

from appxray.adapters import RouteEntry
from appxray.features import MERGE_SIMILARITY, build_feature_map
from appxray.graph import build_graph
from appxray.scan_js import scan_repo
from appxray.symbols import build_symbols


def make(tmp_path, files):
    for p, s in files.items():
        f = tmp_path / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(s)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path)
    return scan_repo(tmp_path)


def screen(name, uses, text=None, extra=""):
    imps = "".join(f"import {{{u}}} from '../{u}'\n" for u in ["Layout", *uses])
    body = "".join(f"<{u}/>" for u in uses)
    head = f"<h1>{text}</h1>" if text else ""
    return f"{imps}{extra}export const {name} = () => <Layout>{head}{body}</Layout>"


def comp(name, text, child=None):
    imp = f"import {{{child}}} from './{child}'\n" if child else ""
    return f"{imp}export const {name} = () => <section><h2>{text}</h2>{f'<{child}/>' if child else ''}</section>"


def app():
    files = {"src/Layout.tsx": "export const Layout = ({children}) => <div>{children}</div>",
             "src/Orphan.tsx": "export const Orphan = () => null",
             "src/Orphan.test.tsx": "import {Orphan} from './Orphan'"}
    common = ["Profile", "Security", "Billing", "Language", "Notifications", "Theme"]
    for n in common:
        files[f"src/{n}.tsx"] = comp(n, n + " options", "ProfileDeep" if n == "Profile" else None)
    files["src/ProfileDeep.tsx"] = "export const ProfileDeep = () => <p>deep</p>"
    files["src/screens/Settings.tsx"] = screen("Settings", [*common, "Danger"], "Settings")
    files["src/screens/SettingsAccount.tsx"] = screen("SettingsAccount", [*common, "AccountForm"], "Account")
    files["src/Danger.tsx"] = "export const Danger = () => <button aria-label='Delete everything'/>"
    files["src/AccountForm.tsx"] = "export const AccountForm = () => <input placeholder='Email'/>"
    files["src/screens/Feed.tsx"] = screen("Feed", ["FeedList", "Post"], "Feed")
    files["src/FeedList.tsx"] = "export const FeedList = () => <ul/>"
    files["src/Post.tsx"] = comp("Post", "Posts")
    eps = [RouteEntry("react-navigation", n, f"src/screens/{n}.tsx", "src/Nav.tsx", i)
           for i, n in enumerate(["Settings", "SettingsAccount", "Feed"])]
    for i in range(7):                                  # filler screens so a file reached by 2 screens is below 30%
        files[f"src/screens/P{i}.tsx"] = screen(f"P{i}", [], None)
        eps.append(RouteEntry("react-navigation", f"P{i}", f"src/screens/P{i}.tsx", "src/Nav.tsx", 10 + i))
    return files, eps


def build(root, fs, eps, **kw):
    g = build_graph(fs)
    return build_feature_map(fs, g, eps, build_symbols(root, g), **kw)


def run(tmp_path, **kw):
    files, eps = app()
    return build(tmp_path, make(tmp_path, files), eps, **kw)


def test_features_merge_and_names(tmp_path):
    assert MERGE_SIMILARITY == 0.5
    fm = run(tmp_path)
    by = {f.name: f for f in fm.features}
    assert {"Settings", "Feed"} <= set(by)
    assert sorted(e.route for e in by["Settings"].route_entries) == ["Settings", "SettingsAccount"]
    assert [e.route for e in by["Feed"].route_entries] == ["Feed"]
    assert fm.grouping == "similarity"                   # no URLs anywhere
    assert len(fm.features) == 2 + 7                      # Settings, Feed and the 7 fillers
    assert by["P3"].route_entries[0].route == "P3"         # no text: named from the route


def test_shared_layout_is_not_a_section_and_sections_use_text(tmp_path):
    fm = run(tmp_path)
    assert fm.marker["src/Layout.tsx"] == "app-wide"
    names = dict((f, n) for n, f in next(f for f in fm.features if f.name == "Settings").sections)
    assert "src/Layout.tsx" not in names
    assert names["src/Profile.tsx"] == "Profile options"                 # first visible string
    assert names["src/Danger.tsx"] == "Delete everything"                # aria-label counts
    assert names["src/AccountForm.tsx"] == "Email"
    assert "src/ProfileDeep.tsx" not in names                            # only the first non-shared component on a path


def test_share_file_feature_and_unreached(tmp_path):
    fm = run(tmp_path)
    s = next(f for f in fm.features if f.name == "Settings")
    assert s.files["src/Profile.tsx"] == 1.0 and s.files["src/Danger.tsx"] == 0.5
    assert fm.file_feature["src/Profile.tsx"] == "src/screens/Settings.tsx#Settings"      # ids, not names
    assert fm.file_feature["src/FeedList.tsx"] == "src/screens/Feed.tsx#Feed"
    assert "src/Layout.tsx" not in fm.file_feature
    assert fm.unreached == ["src/Orphan.tsx"]                            # test files are not listed


def test_rename_from_config_wins(tmp_path):
    fm = run(tmp_path, rename={"Settings": "Preferences"})
    assert "Preferences" in {f.name for f in fm.features} and "Settings" not in {f.name for f in fm.features}
    assert fm.file_feature["src/Profile.tsx"] == "src/screens/Settings.tsx#Settings"      # the owner is still the id


def test_single_screen_and_no_screens(tmp_path):
    files, eps = app()
    fs = make(tmp_path, files)
    assert len(build(tmp_path, fs, eps[:1]).features) == 1
    assert build(tmp_path, fs, []).features == []


# ---------------------------------------------------------------- ownership never depends on names
import re


def snapshot(fm):
    """Everything that must not depend on names: groups (by id), owners, section files."""
    return ({f.id: sorted(e.route for e in f.route_entries) for f in fm.features},
            dict(fm.file_feature), {f.id: [p for _, p in f.sections] for f in fm.features})


def test_renaming_every_feature_changes_no_owner(tmp_path):
    base = snapshot(run(tmp_path / "a"))
    fm = run(tmp_path / "b", rename={f.name: f"Renamed {i}" for i, f in enumerate(run(tmp_path / "c").features)})
    assert {f.name for f in fm.features} == {f"Renamed {i}" for i in range(len(fm.features))}
    assert snapshot(fm) == base
    assert all(v in base[0] for v in fm.file_feature.values())              # owners are ids, not names


def test_deleting_all_strings_changes_no_group_owner_or_section_file(tmp_path):
    files, eps = app()
    plain = {p: re.sub(r"(aria-label|placeholder)='[^']*'", "", re.sub(r">[^<>{}]+<", "><", s)) for p, s in files.items()}
    assert plain != files
    fs = make(tmp_path / "a", files); fp = make(tmp_path / "b", plain)
    assert not any(f.strings for f in fp)
    assert snapshot(build(tmp_path / "a", fs, eps)) == snapshot(build(tmp_path / "b", fp, eps))


def test_reversing_entry_point_order_changes_no_owner_or_id(tmp_path):
    files, eps = app()
    fs = make(tmp_path, files)
    assert snapshot(build(tmp_path, fs, eps)) == snapshot(build(tmp_path, fs, eps[::-1]))


def test_two_features_renamed_to_one_name_stay_two_features(tmp_path):
    fm = run(tmp_path, rename={"P1": "Same", "P2": "Same"})
    assert len(fm.features) == 9
    same = [f for f in fm.features if f.name.startswith("Same")]
    assert len(same) == 2 and same[0].id != same[1].id
    assert fm.file_feature["src/screens/P1.tsx"] != fm.file_feature["src/screens/P2.tsx"]


# ---------------------------------------------------------------- names are config > route > file stem
def test_ui_text_never_names_a_feature(tmp_path):
    files = {"src/Layout.tsx": "export const Layout = ({children}) => <div>{children}</div>",
             "src/screens/ProfileList.tsx": "export const ProfileList = () => <div><p>Could not load list</p>"
                                            "<p>Could not load list</p><p>Could not load list</p></div>"}
    fs = make(tmp_path, files)
    eps = [RouteEntry("react-navigation", "ProfileList", "src/screens/ProfileList.tsx", "src/Nav.tsx", 1)]
    fm = build(tmp_path, fs, eps)
    assert [f.name for f in fm.features] == ["ProfileList"]


def test_main_screen_is_the_largest_reachable_set(tmp_path):
    files, eps = app()
    common = ["Profile", "Security", "Billing", "Language", "Notifications", "Theme", "M1", "M2", "M3", "M4"]
    for n in ("Extra", "M1", "M2", "M3", "M4"):
        files[f"src/{n}.tsx"] = f"export const {n} = () => <p/>"
    files["src/screens/Settings.tsx"] = screen("Settings", [*common, "Danger"], "Settings")
    files["src/screens/SettingsAccount.tsx"] = screen("SettingsAccount", [*common, "AccountForm", "Extra"], "Account")
    fs = make(tmp_path, files)
    fm = build(tmp_path, fs, eps)
    f = next(f for f in fm.features if len(f.route_entries) == 2)
    assert f.name == "SettingsAccount" and f.id == "src/screens/SettingsAccount.tsx#SettingsAccount"


def test_renames_match_any_of_name_route_or_file_in_any_case(tmp_path):
    for key in ("settings", "SETTINGS", "src/screens/settings.tsx"):
        fm = run(tmp_path / key.replace("/", "_"), rename={key: "Preferences"})
        assert "Preferences" in {f.name for f in fm.features}, key


def test_configured_names_are_left_exactly_as_written(tmp_path):
    fm = run(tmp_path, rename={"P1": "Same", "P2": "Same"})
    assert [f.name for f in fm.features].count("Same") == 2 and len(fm.features) == 9


# ---------------------------------------------------------------- sections follow render order
def _screen_app(tmp_path, body, extra=None):
    files = {"src/Layout.tsx": "export const Layout = ({children}) => <div>{children}</div>"}
    for n in ("Z", "A", "M"):
        files[f"src/{n}.tsx"] = f"export const {n} = () => <p/>"
    files["src/screens/S.tsx"] = ("import {Layout} from '../Layout'\nimport {A} from '../A'\nimport {Z} from '../Z'\n"
                                  "import {M} from '../M'\nexport const S = () => (\n" + body + "\n)")
    files.update(extra or {})
    return make(tmp_path, files)


def test_sections_are_in_render_order_not_path_order(tmp_path):
    fs = _screen_app(tmp_path, "<Layout>\n<Z/>\n<A/>\n<Z/>\n</Layout>")
    g = build_graph(fs)
    from appxray.features import _sections
    assert [p for _, p in _sections(g, g.infos, "src/screens/S.tsx", {"src/Layout.tsx"})] == ["src/Z.tsx", "src/A.tsx"]
    eps = [RouteEntry("react-navigation", "S", "src/screens/S.tsx", "src/Nav.tsx", 1)]
    for i in range(5):                                   # with one screen everything it reaches would be shared
        (tmp_path / f"src/screens/F{i}.tsx").write_text("export const F = () => null")
        eps.append(RouteEntry("react-navigation", f"F{i}", f"src/screens/F{i}.tsx", "src/Nav.tsx", 2 + i))
    subprocess.run(["git", "add", "-A"], cwd=tmp_path)
    fs = scan_repo(tmp_path)
    assert [p for _, p in next(f for f in build(tmp_path, fs, eps).features if f.name == "S").sections] == ["src/Layout.tsx", "src/Z.tsx", "src/A.tsx"]


def test_a_shared_wrapper_keeps_its_position(tmp_path):
    fs = _screen_app(tmp_path, "<><Z/>\n<W/>\n<A/></>",
                     {"src/W.tsx": "import {M} from './M'\nexport const W = () => <M/>",
                      "src/screens/S.tsx": "import {A} from '../A'\nimport {Z} from '../Z'\nimport {W} from '../W'\n"
                                           "export const S = () => (\n<><Z/>\n<W/>\n<A/></>\n)"})
    g = build_graph(fs)
    from appxray.features import _sections
    got = [p for _, p in _sections(g, g.infos, "src/screens/S.tsx", {"src/W.tsx"})]   # W shared, its child M is not
    assert got == ["src/Z.tsx", "src/M.tsx", "src/A.tsx"]
