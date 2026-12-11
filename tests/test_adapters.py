import pytest

from appxray import adapters
from fixtures import apps


def routes(det, framework):
    return {e.route: e.file for e in det.route_entries if e.framework == framework}


@pytest.mark.parametrize("files, framework, expected", [
    (apps.NEXT_APP, "nextjs-app", apps.NEXT_APP_EXPECTED),
    (apps.NEXT_PAGES, "nextjs-pages", apps.NEXT_PAGES_EXPECTED),
    (apps.EXPO_ROUTER, "expo-router", apps.EXPO_ROUTER_EXPECTED),
    (apps.REMIX, "remix", apps.REMIX_EXPECTED),
])
def test_file_based_routers(tmp_path, files, framework, expected):
    root = apps.write_repo(tmp_path, files)
    det = adapters.find_route_entries(root)
    assert [f for f, _ in det.frameworks] == [framework]
    assert routes(det, framework) == expected


def test_react_router_jsx_and_objects_follow_barrels(tmp_path):
    root = apps.write_repo(tmp_path, apps.REACT_ROUTER)
    det = adapters.find_route_entries(root)
    assert [f for f, _ in det.frameworks] == ["react-router"]
    got = {(e.route, e.file) for e in det.route_entries}
    assert set(apps.REACT_ROUTER_EXPECTED.items()) <= got
    assert apps.REACT_ROUTER_INDEX in got
    assert all(e.line > 1 for e in det.route_entries)          # points at the <Route>/{path} line


def test_react_navigation_screens_and_unresolved(tmp_path):
    root = apps.write_repo(tmp_path, apps.REACT_NAVIGATION)
    det = adapters.find_route_entries(root)
    assert [f for f, _ in det.frameworks] == ["react-navigation"]
    resolved = {e.route: e.file for e in det.route_entries if e.file}
    assert resolved == apps.REACT_NAVIGATION_EXPECTED
    assert [e.route for e in det.unresolved] == [apps.REACT_NAVIGATION_UNRESOLVED]
    home = next(e for e in det.route_entries if e.route == "Home")
    assert (home.declared_in, home.line) == ("src/Navigation.tsx", 10)


def test_unknown_framework_falls_back_to_manual_globs(tmp_path):
    root = apps.write_repo(tmp_path, {
        "package.json": apps.pkg("preact"),
        "src/views/Home.tsx": "export function Home() { return null }",
        "src/views/Help.tsx": "export function Help() { return null }",
        "src/lib/util.ts": "export const x = 1",
    })
    assert [f for f, _ in adapters.find_route_entries(root).frameworks] == ["manual"]
    assert adapters.find_route_entries(root).route_entries == []
    det = adapters.find_route_entries(root, extra=["src/views/*.tsx"])
    assert sorted(e.file for e in det.route_entries) == ["src/views/Help.tsx", "src/views/Home.tsx"]


def test_framework_override(tmp_path):
    root = apps.write_repo(tmp_path, apps.NEXT_APP)
    det = adapters.find_route_entries(root, framework="nextjs-pages")
    assert [f for f, _ in det.frameworks] == ["nextjs-pages"] and det.route_entries == []
    with pytest.raises(ValueError):
        adapters.find_route_entries(root, framework="angular")


def test_grafana_routes_screens_and_skips(tmp_path):
    root = apps.write_repo(tmp_path, apps.GRAFANA_ROUTES)
    det = adapters.find_route_entries(root)
    assert [f for f, _ in det.frameworks] == ["grafana-routes"]
    eps = [e for e in det.route_entries if e.framework == "grafana-routes"]
    assert {e.route: e.file for e in eps if e.file} == apps.GRAFANA_ROUTES_EXPECTED
    skipped = {e.route: e.note for e in eps if e.file is None}
    assert set(skipped) == set(apps.GRAFANA_ROUTES_SKIPPED)
    for r, why in apps.GRAFANA_ROUTES_SKIPPED.items():
        assert why in skipped[r]
    shared = [e for e in eps if e.file and e.file.endswith("Page.tsx") and "notebook" in e.file]
    assert len(shared) == 2                                  # two routes, one screen file
    assert next(e for e in eps if e.route == "/").line == 12
    assert next(e for e in eps if e.route == "/alerting").declared_in == "public/app/features/alerting/routes.tsx"


def test_grafana_routes_every_path_line_is_accounted_for(tmp_path):
    root = apps.write_repo(tmp_path, apps.GRAFANA_ROUTES)
    det = adapters.find_route_entries(root)
    src = (root / "public/app/routes/routes.tsx").read_text()
    n_paths = src.count("path:")
    in_file = [e for e in det.route_entries if e.declared_in == "public/app/routes/routes.tsx" and not e.route.startswith("<")]
    assert len(in_file) == n_paths


def test_grafana_routes_follow_same_file_functions_and_returned_arrays(tmp_path):
    root = apps.write_repo(tmp_path, apps.GRAFANA_ROUTES_MORE)
    got = {e.route: e.file for e in adapters.find_route_entries(root).route_entries if e.file}
    assert got["/profile"] == "public/app/features/profile/Edit.tsx"
    assert got["/support"] == "public/app/features/support/Bundle.tsx"


def test_grafana_route_paths_read_from_an_imported_constant_object(tmp_path):
    files = dict(apps.GRAFANA_ROUTES_MORE)
    files["public/app/features/datasources/constants.ts"] = (
        "export const DATASOURCES_ROUTES: DataSourcesRoutes = {\n  List: '/datasources',\n  New: '/datasources/new',\n} as const;\n")
    files["public/app/features/datasources/List.tsx"] = "export default function List() { return null }"
    files["public/app/routes/routes.tsx"] = (
        "import { DATASOURCES_ROUTES } from 'app/features/datasources/constants'\n"
        + files["public/app/routes/routes.tsx"].replace(
            "    ...getProfileRoutes(),\n",
            "    ...getProfileRoutes(),\n    { path: DATASOURCES_ROUTES.List, component: SafeDynamicImport(() => import('app/features/datasources/List')) },\n"))
    root = apps.write_repo(tmp_path, files)
    got = {e.route: e.file for e in adapters.find_route_entries(root).route_entries if e.file}
    assert got["/datasources"] == "public/app/features/datasources/List.tsx"


def test_grafana_route_template_paths_fill_in_imported_string_constants(tmp_path):
    files = dict(apps.GRAFANA_ROUTES_MORE)
    files["public/app/features/connections/constants.ts"] = "export const ROUTE_BASE_ID = 'connections';\n"
    files["public/app/features/connections/Connections.tsx"] = "export default function Connections() { return null }"
    files["public/app/features/connections/routes.tsx"] = (
        "import { ROUTE_BASE_ID } from './constants';\n"
        "export function getRoutes() {\n  return [{ path: `/${ROUTE_BASE_ID}/*`,"
        " component: SafeDynamicImport(() => import('app/features/connections/Connections')) }];\n}\n")
    files["public/app/routes/routes.tsx"] = (
        "import { getRoutes as getDataConnectionsRoutes } from 'app/features/connections/routes'\n"
        + files["public/app/routes/routes.tsx"].replace("    ...getProfileRoutes(),\n", "    ...getProfileRoutes(),\n    ...getDataConnectionsRoutes(),\n"))
    root = apps.write_repo(tmp_path, files)
    got = {e.route: e.file for e in adapters.find_route_entries(root).route_entries if e.file}
    assert got["/connections/*"] == "public/app/features/connections/Connections.tsx"


def _grafana_with(tmp_path, urls_ts, path_expr, imports="import { renderUrl, BASE } from 'app/features/nb/urls';\n"):
    files = dict(apps.GRAFANA_ROUTES_MORE)
    files["public/app/features/nb/urls.ts"] = urls_ts
    files["public/app/features/nb/Page.tsx"] = "export default function Page() { return null }"
    files["public/app/routes/routes.tsx"] = imports + files["public/app/routes/routes.tsx"].replace(
        "    ...getProfileRoutes(),\n", "    ...getProfileRoutes(),\n    { path: " + path_expr +
        ", component: SafeDynamicImport(() => import('app/features/nb/Page')) },\n")
    root = apps.write_repo(tmp_path, files)
    det = adapters.find_route_entries(root)
    return {e.route: e.file for e in det.route_entries if e.file}, det


def test_grafana_route_path_built_by_a_function_call_is_filled_in(tmp_path):
    urls = ("export const BASE = '/notebooks';\n"
            "export function viewUrl(uid: string): string { return `${BASE}/${uid}`; }\n"
            "export function renderUrl(uid: string): string { return `${viewUrl(uid)}/render`; }\n")
    got, _ = _grafana_with(tmp_path, urls, "renderUrl(':uid')")
    assert got["/notebooks/:uid/render"] == "public/app/features/nb/Page.tsx"
    assert not any("renderUrl" in r for r in got)


def test_grafana_route_path_from_an_arrow_function_with_an_expression_body(tmp_path):
    urls = "export const BASE = '/nb';\nexport const renderUrl = (uid: string) => `${BASE}/${uid}/r`;\n"
    got, _ = _grafana_with(tmp_path, urls, "renderUrl(':id')")
    assert "/nb/:id/r" in got


def test_grafana_route_path_from_a_call_that_is_not_constant_is_unresolved_never_call_text(tmp_path):
    urls = "export function renderUrl(uid: string): string { const x = uid + Math.random(); return x; }\n"
    got, det = _grafana_with(tmp_path, urls, "renderUrl(':uid')")
    assert not any("renderUrl" in r for r in got)
    assert any("renderUrl" in (e.note or "") or e.route == "<renderUrl(...)>" for e in det.unresolved)


ROUTES_FROM_CONSTANTS = {
    "package.json": apps.pkg("react", "react-router-dom"),
    "src/paths.ts": ("export const ROUTES = { home: '/', settings: '/settings', account: 'account' } as const\n"
                     "export const BASE = '/admin'\n"
                     "export const p = (x) => `${BASE}/${x}`\n"),
    "src/pages/Home.tsx": "export const Home = () => null",
    "src/pages/Settings.tsx": "export const Settings = () => null",
    "src/pages/Account.tsx": "export const Account = () => null",
    "src/pages/Users.tsx": "export const Users = () => null",
    "src/pages/Audit.tsx": "export const Audit = () => null",
    "src/pages/Billing.tsx": "export default function Billing() { return null }",
    "src/pages/Help.tsx": "export const Help = () => null",
    "src/pages/Beta.tsx": "export const Beta = () => null",
    "src/admin/routes.tsx": (
        "import { BASE, p } from '../paths'\n"
        "import { Users } from '../pages/Users'\n"
        "import { Audit } from '../pages/Audit'\n"
        "export function adminRoutes() {\n"
        "  const base = BASE\n"
        "  return [\n"
        "    { path: p('users'), element: <Users /> },\n"
        "    { path: `${BASE}/audit`, Component: Audit },\n"
        "  ]\n"
        "}\n"
    ),
    "src/router.tsx": (
        "import { createBrowserRouter } from 'react-router-dom'\n"
        "import { ROUTES } from './paths'\n"
        "import { Home } from './pages/Home'\n"
        "import { Settings } from './pages/Settings'\n"
        "import { Account } from './pages/Account'\n"
        "import { Help } from './pages/Help'\n"
        "import { Beta } from './pages/Beta'\n"
        "import { adminRoutes } from './admin/routes'\n"
        "const settingsChildren = [{ path: ROUTES.account, element: <Account /> }]\n"
        "const helpRoute = { path: '/help', element: <Help /> }\n"
        "const routes = [\n"
        "  { path: ROUTES.home, element: <Home /> },\n"
        "  { path: ROUTES.settings, element: <Settings />, children: settingsChildren },\n"
        "  { path: '/billing', lazy: () => import('./pages/Billing') },\n"
        "  helpRoute,\n"
        "  ...adminRoutes(),\n"
        "  ...(FLAGS.beta ? [{ path: '/beta', element: <Beta /> }] : []),\n"
        "  { path: window.location.pathname, element: <Home /> },\n"
        "  ...pluginRoutes,\n"
        "]\n"
        "export const router = createBrowserRouter(routes.concat([]))\n"
    ),
}


def test_react_router_paths_from_constants_in_arrays_built_by_functions(tmp_path):
    root = apps.write_repo(tmp_path, ROUTES_FROM_CONSTANTS)
    det = adapters.find_route_entries(root)
    got = {(e.route, e.file) for e in det.route_entries if e.file}
    assert got == {("/", "src/pages/Home.tsx"), ("/settings", "src/pages/Settings.tsx"),
                   ("/settings/account", "src/pages/Account.tsx"), ("/billing", "src/pages/Billing.tsx"),
                   ("/help", "src/pages/Help.tsx"), ("/admin/users", "src/pages/Users.tsx"),
                   ("/admin/audit", "src/pages/Audit.tsx"), ("/beta", "src/pages/Beta.tsx")}
    notes = sorted(e.note for e in det.unresolved)
    assert notes == ["route path window.location.pathname is not a constant (not read)",
                     "routes in pluginRoutes (not found or from a package)"]
    assert all(e.route.startswith("<src/router.tsx:") for e in det.unresolved)   # never filed under a parent's path


def test_react_router_jsx_path_from_a_constant_and_a_non_constant_one(tmp_path):
    root = apps.write_repo(tmp_path, {
        "package.json": apps.pkg("react", "react-router-dom"),
        "src/paths.ts": "export const PATHS = { inbox: '/inbox', thread: ':id' }",
        "src/Inbox.tsx": "export const Inbox = () => null",
        "src/Thread.tsx": "export const Thread = () => null",
        "src/App.tsx": ("import { Routes, Route } from 'react-router-dom'\nimport { PATHS } from './paths'\n"
                        "import { Inbox } from './Inbox'\nimport { Thread } from './Thread'\n"
                        "export const App = ({ dyn }) => <Routes>\n"
                        "  <Route path={PATHS.inbox} element={<Inbox />}><Route path={PATHS.thread} element={<Thread />} /></Route>\n"
                        "  <Route path={dyn} element={<Inbox />}><Route path=\"x\" element={<Thread />} /></Route>\n"
                        "</Routes>\n"),
    })
    det = adapters.find_route_entries(root)
    assert {(e.route, e.file) for e in det.route_entries if e.file} == {("/inbox", "src/Inbox.tsx"),
                                                                      ("/inbox/:id", "src/Thread.tsx")}
    assert sorted(e.note for e in det.unresolved) == ["inside a route whose path was not read",
                                                      "route path dyn is not a constant (not read)"]


def test_route_path_constants_with_two_values_aliases_concatenation_and_lazy_namespace_components(tmp_path):
    """Outline's patterns: `homePath()` returns `cond ? "/" : "/home"` (both are routes), a slug imported under another
    name, `"/a" + "/b"`, and `component={Scenes.Home.Component}` where Scenes holds `lazy(() => import(…))` consts."""
    root = apps.write_repo(tmp_path, {
        "package.json": apps.pkg("react", "react-router-dom"),
        "src/helpers.ts": ("export function homePath() { return env.SHARE ? '/' : '/home' }\n"
                           "export const matchSlug = ':slug'\nexport const docs = () => '/doc' + 's'\n"),
        "src/scenes.ts": "export const Home = lazy(() => import('./scenes/Home'))\nexport const Doc = lazy(() => import('./scenes/Doc'))\n",
        "src/scenes/Home.tsx": "export default () => null",
        "src/scenes/Doc.tsx": "export default () => null",
        "src/Login.tsx": "export default () => null",
        "src/App.tsx": ("import { Route } from 'react-router-dom'\nimport * as Scenes from './scenes'\n"
                        "import { homePath, matchSlug as slug, docs } from './helpers'\n"
                        "const Login = lazy(() => import('./Login'))\n"
                        "export const App = () => <>\n"
                        "  <Route path={`${homePath()}/:tab?`} component={Scenes.Home.Component} />\n"
                        "  <Route path={`${docs()}/${slug}`} component={Scenes.Doc.Component} />\n"
                        "  <Route path=\"/login\" component={Login} />\n"
                        "</>\n"),
    })
    det = adapters.find_route_entries(root)
    assert {(e.route, e.file) for e in det.route_entries} == {
        ("/:tab?", "src/scenes/Home.tsx"), ("/home/:tab?", "src/scenes/Home.tsx"),
        ("/docs/:slug", "src/scenes/Doc.tsx"), ("/login", "src/Login.tsx")}
