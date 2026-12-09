"""Screens, the shell, markers, and features as URL sections."""
import subprocess

from appxray.adapters import EntryPoint
from appxray.features import build_feature_map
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
    fs = scan_repo(tmp_path)
    g = build_graph(fs)
    return fs, g, build_symbols(tmp_path, g)


def nav(route, file, line=1):
    return EntryPoint("react-navigation", route, file, "src/Nav.tsx", line)


def run(tmp_path, files, eps, **kw):
    fs, g, sym = make(tmp_path, files)
    return build_feature_map(fs, g, eps, sym, **kw)


# ---------------------------------------------------------------- markers
def marker_app():
    f = {"src/App.tsx": "import {Shell} from './Shell'\nimport {Both} from './Both'\nexport default () => <Shell><Both/></Shell>",
         "src/Shell.tsx": "export const Shell = ({children}) => <div>{children}</div>",
         "src/Both.tsx": "export const Both = () => <p/>",                      # shell and S1: a file a screen uses
         "src/Orphan.ts": "export const orphan = 1",
         "src/Dbg.ts": "export const dbg = 1", "src/DbgOnly.ts": "export const dbgOnly = 1",
         "src/One.ts": "export const one = 1", "src/Two.ts": "export const two = 1", "src/Three.ts": "export const three = 1",
         "src/Four.ts": "export const four = 1",
         "src/Debug.tsx": "import {dbgOnly} from './DbgOnly'\nimport {Both} from './Both'\nexport const Debug = () => <p>{dbgOnly}<Both/></p>"}
    uses = {"S1": ["One", "Two", "Three", "Four", "Both"], "S2": ["Two", "Three", "Four"], "S3": ["Three", "Four"], "S4": ["Four"]}
    for n, us in uses.items():
        f[f"src/{n}.tsx"] = "".join(f"import {{{u.lower()}}} from './{u}'\n" if u != "Both" else "import {Both} from './Both'\n" for u in us) + \
            f"export const {n} = () => <p>{{[{','.join(u.lower() if u != 'Both' else 'Both' for u in us)}]}}</p>"
    eps = [nav(n, f"src/{n}.tsx") for n in uses] + [nav("Debug", "src/Debug.tsx", 9)]
    f["src/Dbg.ts"] = "import {dbgOnly} from './DbgOnly'\nexport const dbg = dbgOnly"                  # only imported by Debug below
    f["src/Debug.tsx"] = "import {dbg} from './Dbg'\nimport {Both} from './Both'\nexport const Debug = () => <p>{dbg}<Both/></p>"
    return f, eps


def test_one_case_per_marker(tmp_path):
    files, eps = marker_app()
    fm = run(tmp_path, files, eps, ignore=["Debug"])
    u = fm.used_by
    assert len(fm.features) == 4 and {s.route for s in fm.ignored} == {"Debug"}              # precondition: 4 features, Debug dropped
    assert (len(u["src/One.ts"]), len(u["src/Two.ts"]), len(u["src/Three.ts"]), len(u["src/Four.ts"])) == (1, 2, 3, 4)
    m = fm.marker
    assert m["src/One.ts"] == "feature" and m["src/Two.ts"] == "few" and m["src/Three.ts"] == "few"
    assert m["src/Four.ts"] == "app-wide"
    assert m["src/Shell.tsx"] == "shell" and m["src/App.tsx"] == "shell"
    assert all(m[p] == "ignored screens only" for p in ("src/Dbg.ts", "src/DbgOnly.ts", "src/Debug.tsx"))
    assert m["src/Orphan.ts"] == "not found"


def test_shell_never_takes_a_file_a_screen_uses(tmp_path):
    files, eps = marker_app()
    fm = run(tmp_path, files, eps, ignore=["Debug"])
    assert "src/Both.tsx" in fm.shell_reach and len(fm.used_by["src/Both.tsx"]) == 1        # precondition: shell reaches it, S1 uses it
    assert fm.marker["src/Both.tsx"] == "feature" and "src/Both.tsx" not in fm.shell
    assert not (fm.shell & set(fm.used_by))                                                  # no file is both


def test_a_file_used_by_the_shell_and_an_ignored_screen_is_shell(tmp_path):
    files, eps = marker_app()
    files["src/Dbg.ts"] = "import {Shell} from './Shell'\nexport const dbg = Shell"
    fm = run(tmp_path, files, eps, ignore=["Debug"])
    assert fm.marker["src/Shell.tsx"] == "shell"


def test_duplicate_registration_is_one_screen_with_all_routes(tmp_path):
    files = {"src/A.tsx": "export const A = () => <p/>"}
    eps = [nav("Zeta", "src/A.tsx", 1), nav("Alpha", "src/A.tsx", 2), EntryPoint("manual", "src/A.tsx", "src/A.tsx", "src/A.tsx", 1)]
    fm = run(tmp_path, files, eps)
    assert len(eps) == 3                                                                     # precondition
    (s,) = fm.screens
    assert s.file == "src/A.tsx" and s.routes == ["Alpha", "Zeta", "src/A.tsx"] and s.route == "Alpha"
    assert len(fm.features) == 1


def test_a_platform_variant_screen_is_one_screen(tmp_path):
    files = {"src/A.tsx": "export const A = () => <p/>", "src/A.web.tsx": "export const A = () => <b/>"}
    eps = [nav("A", "src/A.tsx"), nav("A2", "src/A.web.tsx")]
    (s,) = run(tmp_path, files, eps).screens
    assert s.file == "src/A.tsx" and s.routes == ["A", "A2"]


def test_shell_roots_are_detected_with_extensions_and_variants_and_config_overrides_them(tmp_path):
    files = {"index.js": "import './src/App'", "src/App.native.tsx": "import {x} from './x'\nexport default () => x",
             "src/x.ts": "export const x = 1", "src/Boot.tsx": "import {y} from './y'\nexport const Boot = () => y",
             "src/y.ts": "export const y = 1", "src/S.tsx": "export const S = () => <p/>"}
    eps = [nav("S", "src/S.tsx")]
    fm = run(tmp_path / "a", files, eps)
    assert fm.shell_roots == ["index.js", "src/App.native.tsx"]                              # the node path of a platform variant
    assert fm.marker["src/x.ts"] == "shell" and fm.marker["src/y.ts"] == "not found"
    fm = run(tmp_path / "b", files, eps, shell=["src/Boot.tsx"])
    assert fm.shell_roots == ["src/Boot.tsx"]
    assert fm.marker["src/y.ts"] == "shell" and fm.marker["src/x.ts"] == "not found"        # the override replaces detection


def test_next_root_layout_is_shell_and_a_nested_layout_belongs_to_the_screens_below_it(tmp_path):
    files = {"app/layout.tsx": "import {Nav} from '../Nav'\nexport default ({children}) => <Nav>{children}</Nav>",
             "app/loading.tsx": "export default () => <p>…</p>",
             "app/page.tsx": "export default () => <p>home</p>",
             "app/settings/layout.tsx": "import {Tabs} from '../../Tabs'\nexport default ({children}) => <Tabs>{children}</Tabs>",
             "app/settings/page.tsx": "export default () => <p>settings</p>",
             "app/settings/profile/page.tsx": "export default () => <p>profile</p>",
             "app/other/page.tsx": "export default () => <p>other</p>",
             "Nav.tsx": "export const Nav = ({children}) => <nav>{children}</nav>",
             "Tabs.tsx": "export const Tabs = ({children}) => <div>{children}</div>"}
    eps = [EntryPoint("nextjs-app", r, f"app{r if r != '/' else ''}/page.tsx", f"app{r if r != '/' else ''}/page.tsx", 1)
           for r in ("/", "/settings", "/settings/profile", "/other")]
    fm = run(tmp_path, files, eps)
    assert fm.shell_roots == ["app/layout.tsx", "app/loading.tsx"]
    assert fm.marker["Nav.tsx"] == "shell" and fm.marker["app/layout.tsx"] == "shell"
    by = {s.route: s for s in fm.screens}
    assert "app/settings/layout.tsx" in by["/settings"].starts and "app/settings/layout.tsx" in by["/settings/profile"].starts
    assert "app/settings/layout.tsx" not in by["/other"].starts and "app/settings/layout.tsx" not in by["/"].starts
    owner = {s.route: f.id for f in fm.features for s in f.screens}
    users = set(fm.used_by["Tabs.tsx"])
    assert {owner["/settings"], owner["/settings/profile"]} <= users and not ({owner["/other"], owner["/"]} & users)


def test_ignore_matches_a_route_or_a_url_glob_and_drops_the_screen(tmp_path):
    files = {f"src/{n}.tsx": f"export const {n} = () => <p/>" for n in ("A", "Sys", "Pref")}
    eps = [EntryPoint("expo-router", "/a", "src/A.tsx", "src/A.tsx", 1), EntryPoint("expo-router", "/sys/log", "src/Sys.tsx", "src/Sys.tsx", 1),
           nav("SharedPreferencesTester", "src/Pref.tsx")]
    fm = run(tmp_path, files, eps, ignore=["/sys/*", "SharedPreferencesTester"])
    assert [s.route for s in fm.screens] == ["/a"] and sorted(s.route for s in fm.ignored) == ["/sys/log", "SharedPreferencesTester"]
    assert len(fm.features) == 1


def test_a_screen_with_one_ignored_route_and_one_normal_route_stays(tmp_path):
    files = {"src/A.tsx": "export const A = () => <p/>"}
    fm = run(tmp_path, files, [nav("Debug", "src/A.tsx"), nav("Real", "src/A.tsx", 2)], ignore=["Debug"])
    assert len(fm.screens) == 1 and fm.ignored == []


def test_navigators_in_the_router_file_are_not_screens(tmp_path):
    files = {"src/Nav.tsx": "import {S} from './S'\nexport const Nav = () => <S/>", "src/S.tsx": "export const S = () => <p/>"}
    eps = [nav("S", "src/S.tsx"), nav("Tabs", "src/Nav.tsx", 2), nav("Ghost", None, 3)]
    fm = run(tmp_path, files, eps)
    assert [s.route for s in fm.screens] == ["S"]


# ---------------------------------------------------------------- features are URL sections
def expo(route, file):
    return EntryPoint("expo-router", route, file, file, 1)


def url_app(routes):
    files = {f"src/s{i}.tsx": f"export const S{i} = () => <p>{i}</p>" for i in range(len(routes))}
    return files, [expo(r, f"src/s{i}.tsx") for i, r in enumerate(routes)]


def test_sections_of_a_url_are_one_feature_and_slash_is_home(tmp_path):
    files, eps = url_app(["/settings/a", "/settings/b", "/", "/profile/[id]"])
    fm = run(tmp_path, files, eps)
    by = {f.id: f for f in fm.features}
    assert sorted(by) == ["/", "/profile", "/settings"]                                      # ids come from the URL segment
    assert sorted(s.route for s in by["/settings"].screens) == ["/settings/a", "/settings/b"] and by["/settings"].name == "settings"
    assert by["/"].name == "Home" and by["/profile"].name == "profile"
    assert fm.grouping == "url"


def test_a_screen_without_a_url_is_its_own_feature_named_by_route_else_file_stem(tmp_path):
    files, eps = url_app(["/settings/a", "/settings/b"])
    files["src/Plain.tsx"] = "export const Plain = () => <p/>"
    files["src/Login/index.tsx"] = "export const Login = () => <p/>"
    eps += [nav("PlainRoute", "src/Plain.tsx"), EntryPoint("manual", "src/Login/index.tsx", "src/Login/index.tsx", "src/Login/index.tsx", 1)]
    fm = run(tmp_path, files, eps)
    by = {f.id: f for f in fm.features}
    assert set(by) == {"/settings", "src/Plain.tsx", "src/Login/index.tsx"}
    assert by["src/Plain.tsx"].name == "PlainRoute" and by["src/Login/index.tsx"].name == "Login"
    assert by["src/Login/index.tsx"].url is None and fm.grouping == "url"


def test_an_app_with_no_urls_keeps_the_similarity_grouping_and_says_so(tmp_path):
    shared = {f"src/c{i}.tsx": f"export const c{i} = () => <p/>" for i in range(6)}
    files = dict(shared)
    for n in ("A", "B"):
        files[f"src/{n}.tsx"] = "".join(f"import {{c{i}}} from './c{i}'\n" for i in range(6)) + f"export const {n} = () => [{','.join(f'c{i}' for i in range(6))}]"
    files["src/C.tsx"] = "export const C = () => <p/>"
    for i in range(6):
        files[f"src/F{i}.tsx"] = "export const F = () => null"
    eps = [nav("A", "src/A.tsx"), nav("B", "src/B.tsx"), nav("C", "src/C.tsx")] + [nav(f"F{i}", f"src/F{i}.tsx") for i in range(6)]
    fm = run(tmp_path, files, eps)
    assert all(s.url is None for s in fm.screens)                                            # precondition: no URLs anywhere
    assert fm.grouping == "similarity"
    ab = next(f for f in fm.features if len(f.screens) == 2)
    assert sorted(s.route for s in ab.screens) == ["A", "B"]                                 # A and B reach the same files: merged


def test_group_override_moves_screens_and_the_longest_glob_wins(tmp_path):
    files, eps = url_app(["/settings/a", "/settings/b", "/other"])
    fm = run(tmp_path, files, eps, group={"/settings/*": "Preferences", "/settings/b": "Special"})
    by = {f.id: f for f in fm.features}
    assert set(by) == {"group:Preferences", "group:Special", "/other"}
    assert [s.route for s in by["group:Preferences"].screens] == ["/settings/a"] and by["group:Special"].name == "Special"
    fm = run(tmp_path / "x", files, eps, group={"Home*": "H"})                                # a glob that matches nothing changes nothing
    assert {f.id for f in fm.features} == {"/settings", "/other"}


def test_renames_and_input_order_change_no_id_or_list(tmp_path):
    files, eps = url_app(["/settings/a", "/settings/b", "/", "/x/y"])
    base = run(tmp_path / "a", files, eps)
    ren = run(tmp_path / "b", files, list(reversed(eps)), rename={"settings": "Prefs", "/x": "Ex"})
    snap = lambda fm: ({f.id: sorted(s.file for s in f.screens) for f in fm.features}, {k: v for k, v in fm.used_by.items()})
    assert snap(base) == snap(ren)
    assert {f.id: f.name for f in ren.features}["/settings"] == "Prefs" and {f.id: f.name for f in ren.features}["/x"] == "Ex"


def test_a_file_keeps_the_list_of_all_features_using_it_and_file_feature_holds_only_exactly_one(tmp_path):
    files, eps = url_app(["/a", "/b", "/c", "/d"])
    files["src/s0.tsx"] = "import {s1} from './s1'\nexport const S0 = () => s1"                  # s1 is used by /a, /b (through s0 and itself)
    files["src/s2.tsx"] = "import {s1} from './s1'\nexport const S2 = () => s1"
    files["src/s1.tsx"] = "export const s1 = 1"
    files["src/s3.tsx"] = "import {priv} from './priv'\nexport const S3 = () => priv"
    files["src/priv.ts"] = "export const priv = 1"
    fm = run(tmp_path, files, eps)
    assert fm.used_by["src/s1.tsx"] == ["/a", "/b", "/c"]                                    # precondition: used by exactly 3 features
    assert "src/s1.tsx" not in fm.file_feature and fm.file_feature["src/priv.ts"] == "/d"
    assert "/b" in fm.used_by["src/s1.tsx"] and fm.used_by["src/s1.tsx"].count("/b") == 1    # its own file is listed under its own feature
    assert fm.marker["src/s1.tsx"] == "few"


def test_a_screen_file_used_by_three_other_features_is_still_listed_under_its_own(tmp_path):
    files, eps = url_app(["/a", "/b", "/c", "/d"])
    for i in (0, 1, 2):
        files[f"src/s{i}.tsx"] = f"import {{s3}} from './s3'\nexport const S{i} = () => s3"
    files["src/s3.tsx"] = "export const s3 = 1"
    fm = run(tmp_path, files, eps)
    assert fm.used_by["src/s3.tsx"] == ["/a", "/b", "/c", "/d"] and fm.marker["src/s3.tsx"] == "app-wide"   # precondition: 4 features
    assert "/d" in fm.used_by["src/s3.tsx"]
    assert "src/s3.tsx" in next(f for f in fm.features if f.id == "/d").files


def test_ids_never_depend_on_a_display_name(tmp_path):
    files, eps = url_app(["/a", "/b"])
    a = run(tmp_path / "a", files, eps)
    b = run(tmp_path / "b", files, eps, rename={"a": "b", "b": "a"})
    assert [f.id for f in a.features] == [f.id for f in b.features] == ["/a", "/b"]
    assert [f.name for f in b.features] == ["b", "a"]


def test_sections_are_the_first_components_in_render_order_that_are_not_app_wide(tmp_path):
    files = {"src/Layout.tsx": "export const Layout = ({children}) => <div>{children}</div>",
             "src/Z.tsx": "export const Z = () => <h2>Z text</h2>", "src/A.tsx": "import {Deep} from './Deep'\nexport const A = () => <Deep/>",
             "src/Deep.tsx": "export const Deep = () => <p/>"}
    eps = []
    for i, n in enumerate(("s0", "s1", "s2", "s3")):                                          # Layout is used by 4 features: app-wide
        body = "<Layout>\n<Z/>\n<A/>\n</Layout>" if n == "s0" else "<Layout/>"
        imps = "import {Layout} from './Layout'\n" + ("import {Z} from './Z'\nimport {A} from './A'\n" if n == "s0" else "")
        files[f"src/{n}.tsx"] = imps + f"export const S = () => (\n{body}\n)"
        eps.append(expo(f"/{n}", f"src/{n}.tsx"))
    fm = run(tmp_path, files, eps)
    assert fm.marker["src/Layout.tsx"] == "app-wide"                                         # precondition
    f0 = next(f for f in fm.features if f.id == "/s0")
    assert f0.sections == [("Z text", "src/Z.tsx"), ("A", "src/A.tsx")]                      # render order, looked through Layout, Deep is below A


def test_react_navigation_urls_come_from_the_literal_that_maps_most_screens(tmp_path):
    from appxray.adapters import AmbiguousUrlMap, screen_urls
    files = {"src/router.ts": "export const router = {Home: ['/', '/index'], Search: '/search', Settings: '/settings', Other: 3,\n"
                              " Profile: '/profile/:name'}",
             "src/other.ts": "export const x = {Home: '/h', Search: '/s'}",
             "src/Nav.tsx": "export const Nav = 1"}
    make(tmp_path, files)
    eps = [nav(n, "src/Nav.tsx") for n in ("Home", "Search", "Settings", "Profile", "Login", "Other")]
    assert screen_urls(tmp_path, eps) == {"Home": "/", "Search": "/search", "Settings": "/settings", "Profile": "/profile/:name"}
    files["src/tie.ts"] = "export const t = {Home: '/x', Search: '/y', Settings: '/z', Profile: '/p'}"
    import pytest
    make(tmp_path / "t", files)
    with pytest.raises(AmbiguousUrlMap):
        screen_urls(tmp_path / "t", eps)
    make(tmp_path / "n", {"src/a.ts": "export const x = {Home: '/h'}"})                      # 1 of 6 screens is less than half: no URLs
    assert screen_urls(tmp_path / "n", eps) == {}


def test_react_navigation_screens_get_their_url_through_the_map(tmp_path):
    files = {"src/s0.tsx": "export const S0 = () => <p/>", "src/s1.tsx": "export const S1 = () => <p/>", "src/s2.tsx": "export const S2 = () => <p/>"}
    eps = [nav("Settings", "src/s0.tsx"), nav("SettingsAccount", "src/s1.tsx"), nav("Plain", "src/s2.tsx")]
    fm = run(tmp_path, files, eps, urls={"Settings": "/settings", "SettingsAccount": "/settings/account"})
    assert {f.id: sorted(s.route for s in f.screens) for f in fm.features} == {"/settings": ["Settings", "SettingsAccount"], "src/s2.tsx": ["Plain"]}


def test_grafana_routes_have_urls_for_feature_grouping():
    from appxray import adapters, features
    e = adapters.EntryPoint("grafana-routes", "/d/:uid/:slug?", "a.tsx", "routes.tsx", 1)
    assert features._url_of(e, {}) == "/d/:uid/:slug?"
    assert features._url_segment(features._url_of(e, {})) == "d"
    assert features._url_of(adapters.EntryPoint("grafana-routes", "DS.List", "a.tsx", "routes.tsx", 1), {}) is None
