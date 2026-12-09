"""Small front-end apps, one per framework adapter, written to a temp dir as a git repo.

Each APP is {path: source}; EXPECTED is {route: component file} the adapter must find."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path


def write_repo(root: Path, files: dict[str, str]) -> Path:
    for p, s in files.items():
        f = root / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(s)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    return root


def pkg(*deps: str) -> str:
    return json.dumps({"name": "fixture", "dependencies": {d: "*" for d in deps}})


NEXT_APP = {
    "package.json": pkg("next", "react"),
    "app/page.tsx": "export default function Home() { return <h1>Home</h1> }",
    "app/settings/page.tsx": "export default function Settings() { return <h1>Settings</h1> }",
    "app/(shop)/cart/page.tsx": "export default function Cart() { return <h1>Cart</h1> }",
    "app/profile/[id]/page.tsx": "export default function Profile() { return <h1>Profile</h1> }",
    "app/settings/layout.tsx": "export default function L({children}) { return children }",
    "app/_lib/page.tsx": "export default function NotARoute() { return null }",
    "app/feed/@modal/(.)photo/page.tsx": "export default function Intercepted() { return null }",
    "app/api/route.ts": "export async function GET() {}",
}
NEXT_APP_EXPECTED = {
    "/": "app/page.tsx",
    "/settings": "app/settings/page.tsx",
    "/cart": "app/(shop)/cart/page.tsx",
    "/profile/[id]": "app/profile/[id]/page.tsx",
}

NEXT_PAGES = {
    "package.json": pkg("next", "react"),
    "src/pages/index.tsx": "export default function Home() { return null }",
    "src/pages/about.tsx": "export default function About() { return null }",
    "src/pages/blog/[slug].tsx": "export default function Post() { return null }",
    "src/pages/_app.tsx": "export default function App() { return null }",
    "src/pages/api/hello.ts": "export default function h() {}",
}
NEXT_PAGES_EXPECTED = {
    "/": "src/pages/index.tsx",
    "/about": "src/pages/about.tsx",
    "/blog/[slug]": "src/pages/blog/[slug].tsx",
}

EXPO_ROUTER = {
    "package.json": pkg("expo", "expo-router", "react-native"),
    "app/_layout.tsx": "export default function Layout() { return null }",
    "app/(tabs)/index.tsx": "export default function Home() { return null }",
    "app/(tabs)/settings.tsx": "export default function Settings() { return null }",
    "app/(tabs)/settings.web.tsx": "export default function SettingsWeb() { return null }",
    "app/+not-found.tsx": "export default function NotFound() { return null }",
    "app/hello+api.ts": "export function GET() {}",
}
EXPO_ROUTER_EXPECTED = {
    "/": "app/(tabs)/index.tsx",
    "/settings": "app/(tabs)/settings.tsx",
}

REMIX = {
    "package.json": pkg("@remix-run/react", "react"),
    "app/root.tsx": "export default function Root() { return null }",
    "app/routes/_index.tsx": "export default function Index() { return null }",
    "app/routes/posts.$id.tsx": "export default function Post() { return null }",
    "app/routes/_auth.login.tsx": "export default function Login() { return null }",
    "app/routes/settings/route.tsx": "export default function Settings() { return null }",
}
REMIX_EXPECTED = {
    "/": "app/routes/_index.tsx",
    "/posts/:id": "app/routes/posts.$id.tsx",
    "/login": "app/routes/_auth.login.tsx",
    "/settings": "app/routes/settings/route.tsx",
}

REACT_ROUTER = {
    "package.json": pkg("react", "react-router-dom"),
    "tsconfig.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["src/*"]}}}',
    "src/pages/Home.tsx": "export function Home() { return <h1>Home</h1> }",
    "src/pages/Settings.tsx": "export default function Settings() { return <h1>Settings</h1> }",
    "src/pages/Account.tsx": "export function Account() { return <h1>Account</h1> }",
    "src/pages/Admin.tsx": "export function Admin() { return null }",
    "src/pages/Users.tsx": "export const Users = () => null",
    "src/pages/index.ts": "export * from './Home'\nexport { Account } from './Account'",
    "src/App.tsx": (
        "import { Routes, Route } from 'react-router-dom'\n"
        "import { Home, Account } from '@/pages'\n"
        "import Settings from './pages/Settings'\n"
        "function Layout() { return null }\n"
        "export function App() {\n"
        "  return (\n"
        "    <Routes>\n"
        "      <Route path=\"/\" element={<Layout />}>\n"
        "        <Route index element={<Home />} />\n"
        "        <Route path=\"settings\" element={<Settings />}>\n"
        "          <Route path=\"account\" element={<Account />} />\n"
        "        </Route>\n"
        "      </Route>\n"
        "    </Routes>\n"
        "  )\n"
        "}\n"
    ),
    "src/admin.tsx": (
        "import { createBrowserRouter } from 'react-router-dom'\n"
        "import { Admin } from './pages/Admin'\n"
        "import { Users } from './pages/Users'\n"
        "export const router = createBrowserRouter([\n"
        "  { path: '/admin', element: <Admin />, children: [\n"
        "    { path: 'users', Component: Users },\n"
        "  ]},\n"
        "])\n"
    ),
}
REACT_ROUTER_EXPECTED = {
    "/": "src/App.tsx",                       # Layout is defined in App.tsx itself
    "/settings": "src/pages/Settings.tsx",
    "/settings/account": "src/pages/Account.tsx",
    "/admin": "src/pages/Admin.tsx",
    "/admin/users": "src/pages/Users.tsx",
}
# the index route shares "/" with its layout; both are kept as entry points
REACT_ROUTER_INDEX = ("/", "src/pages/Home.tsx")

REACT_NAVIGATION = {
    "package.json": pkg("react-native", "@react-navigation/native", "@react-navigation/native-stack"),
    "tsconfig.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"#/*": ["src/*"]}}}',
    "src/view/screens/Home.tsx": "export function HomeScreen() { return <Layout.Screen name=\"home\" /> }",
    "src/__tests__/Nav.test.tsx": "export const T = () => <Stack.Screen name=\"Fake\" component={X} />",
    "src/view/screens/Settings/index.tsx": "export function SettingsScreen() { return null }",
    "src/view/screens/Profile.tsx": "export default function ProfileScreen() { return null }",
    "src/Navigation.tsx": (
        "import { createNativeStackNavigator } from '@react-navigation/native-stack'\n"
        "import { HomeScreen } from '#/view/screens/Home'\n"
        "import { SettingsScreen } from '#/view/screens/Settings'\n"
        "import ProfileScreen from './view/screens/Profile'\n"
        "import { Thing } from 'some-package'\n"
        "const Stack = createNativeStackNavigator()\n"
        "export function Nav() {\n"
        "  return (\n"
        "    <Stack.Navigator>\n"
        "      <Stack.Screen name=\"Home\" component={HomeScreen} />\n"
        "      <Stack.Screen name=\"Settings\" getComponent={() => SettingsScreen} />\n"
        "      <Stack.Screen name=\"Profile\" component={ProfileScreen} options={{ title: 'Profile' }} />\n"
        "      <Stack.Screen name=\"External\" component={Thing} />\n"
        "    </Stack.Navigator>\n"
        "  )\n"
        "}\n"
    ),
}
REACT_NAVIGATION_EXPECTED = {
    "Home": "src/view/screens/Home.tsx",
    "Settings": "src/view/screens/Settings/index.tsx",
    "Profile": "src/view/screens/Profile.tsx",
}
REACT_NAVIGATION_UNRESOLVED = "External"   # component comes from a package: reported, not dropped


GRAFANA_ROUTES = {
    "package.json": pkg("react"),
    "tsconfig.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"app/*": ["public/app/*"]}}}',
    "public/app/features/home/HomeRoute.tsx": "export default function HomeRoute() { return null }",
    "public/app/features/dash/DashPage.tsx": "export default function DashPage() { return null }",
    "public/app/features/explore/Explore.tsx": "export default function Explore() { return null }",
    "public/app/features/admin/Landing.tsx": "export function AdminLanding(p) { return null }",
    "public/app/features/notebook/Page.tsx": "export default function Page() { return null }",
    "public/app/features/alerting/Home.tsx": "export default function AlertHome() { return null }",
    "public/app/features/alerting/List.tsx": "export default function AlertList() { return null }",
    "public/app/features/alerting/routes.tsx": (
        "import { SafeDynamicImport } from 'x'\n"
        "const importAlerting = (f) => SafeDynamicImport(f)\n"
        "export function getAlertingRoutes() {\n"
        "  const routes = [\n"
        "    { path: '/alerting', component: importAlerting(() => import('app/features/alerting/Home')) },\n"
        "    proxied({ path: '/alerting/list', component: importAlerting(() => import('./List')) }),\n"
        "  ]\n"
        "  return routes\n"
        "}\n"
    ),
    "public/app/routes/routes.tsx": (
        "import { Navigate } from 'react-router-dom-v5-compat'\n"                          # 1
        "import { SafeDynamicImport } from '../core/SafeDynamicImport'\n"                  # 2
        "import { AdminLanding } from 'app/features/admin/Landing'\n"                      # 3
        "import { getAlertingRoutes } from 'app/features/alerting/routes'\n"               # 4
        "import { getAppPluginRoutes } from 'app/features/plugins/routes'\n"               # 5
        "const NotebookPage = SafeDynamicImport(() => import('../features/notebook/Page'))\n"  # 6
        "export const extraRoutes = []\n"                                                  # 7
        "export function getAppRoutes() {\n"                                               # 8
        "  const routes = [\n"                                                             # 9
        "    ...getAppPluginRoutes(),\n"                                                   # 10
        "    {\n"                                                                          # 11
        "      path: '/',\n"                                                               # 12
        "      component: SafeDynamicImport(() => import('../features/home/HomeRoute')),\n"
        "    },\n"
        "    {\n"
        "      path: '/d/:uid/:slug?',\n"
        "      component: SafeDynamicImport(\n"
        "        () => import(/* webpackChunkName: \"Dash\" */ '../features/dash/DashPage')\n"
        "      ),\n"
        "    },\n"
        "    ...(cond ? [{ path: '/explore', component: SafeDynamicImport(() => import('../features/explore/Explore')) }] : []),\n"
        "    cond && { path: '/maybe', component: SafeDynamicImport(() => import('../features/explore/Explore')) },\n"
        "    false,\n"
        "    { path: '/admin', component: () => <AdminLanding navId=\"cfg\" /> },\n"
        "    { path: '/old', component: () => <Navigate replace to=\"/admin\" /> },\n"
        "    { path: '/notebooks/new', component: NotebookPage },\n"
        "    { path: '/notebooks/:uid', component: NotebookPage },\n"
        "    { path: '/admin/ext', component: cond ? SafeDynamicImport(() => import('../features/explore/Explore')) : () => <Navigate to=\"/\" /> },\n"
        "    { path: DS.List, component: SafeDynamicImport(() => import('../features/explore/Explore')) },\n"
        "    ...getAlertingRoutes(),\n"
        "    ...extraRoutes,\n"
        "  ]\n"
        "  return routes.filter(Boolean)\n"
        "}\n"
    ),
}
GRAFANA_ROUTES_EXPECTED = {
    "/": "public/app/features/home/HomeRoute.tsx",
    "/d/:uid/:slug?": "public/app/features/dash/DashPage.tsx",
    "/explore": "public/app/features/explore/Explore.tsx",
    "/maybe": "public/app/features/explore/Explore.tsx",
    "/admin": "public/app/features/admin/Landing.tsx",
    "/notebooks/new": "public/app/features/notebook/Page.tsx",
    "/notebooks/:uid": "public/app/features/notebook/Page.tsx",
    "/admin/ext": "public/app/features/explore/Explore.tsx",
    "DS.List": "public/app/features/explore/Explore.tsx",
    "/alerting": "public/app/features/alerting/Home.tsx",
    "/alerting/list": "public/app/features/alerting/List.tsx",
}
GRAFANA_ROUTES_SKIPPED = {                 # route -> start of the reason
    "<plugin routes>": "plugin routes",
    "/old": "redirect",
    "<extraRoutes>": "runtime",
}


# a spread of a function in the same file, and a function that returns a module-level array
GRAFANA_ROUTES_MORE = dict(GRAFANA_ROUTES)
GRAFANA_ROUTES_MORE["public/app/features/profile/Edit.tsx"] = "export default function Edit() { return null }"
GRAFANA_ROUTES_MORE["public/app/features/profile/routes.tsx"] = (
    "const profileRoutes = [{ path: '/profile', component: SafeDynamicImport(() => import('app/features/profile/Edit')) }]\n"
    "export function getProfileRoutes() { return profileRoutes }\n")
GRAFANA_ROUTES_MORE["public/app/features/support/Bundle.tsx"] = "export default function Bundle() { return null }"
GRAFANA_ROUTES_MORE["public/app/routes/routes.tsx"] = (
    "import { getProfileRoutes } from 'app/features/profile/routes'\n"
    + GRAFANA_ROUTES["public/app/routes/routes.tsx"].replace("    ...extraRoutes,\n", "    ...getProfileRoutes(),\n    ...getSupportRoutes(),\n")
    + "function getSupportRoutes() {\n  return [{ path: '/support', component: SafeDynamicImport(() => import('../features/support/Bundle')) }]\n}\n")
