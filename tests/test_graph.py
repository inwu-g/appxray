import math
import subprocess

from appxray.adapters import EntryPoint
from appxray.graph import SHARED_THRESHOLD, build_graph, exclusivity, reachable, router_files, shared
from appxray.scan_js import scan_repo


def make(tmp_path, files):
    for p, s in files.items():
        f = tmp_path / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(s)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path)
    return scan_repo(tmp_path)


APP = {
    "src/util.ts": "export const fmt = (x) => x",
    "src/Provider.tsx": "import {fmt} from './util'\nexport const Provider = ({children}) => <>{children}</>",
    "src/hooks/useFeed.ts": "export function useFeed() { return 1 }",
    "src/Card.tsx": "export const Card = () => <p>card</p>",
    "src/A.tsx": "import {Provider} from './Provider'\nimport {Card} from './Card'\nimport {useFeed} from './hooks/useFeed'\n"
                 "export const A = () => { useFeed(); return <Provider><Card/></Provider> }",
    "src/B.tsx": "import {Provider} from './Provider'\nexport const B = () => <Provider/>",
    "src/C.tsx": "import {Provider} from './Provider'\nimport {fmt} from './util'\nexport const C = () => <Provider>{fmt(1)}</Provider>",
    "src/D.tsx": "import {Provider} from './Provider'\nexport const D = () => <Provider/>",
    "src/E.tsx": "export const E = () => null",
    "src/A.test.tsx": "import {E} from './E'\nimport {A} from './A'\nexport const t = E",
}


def test_edge_kinds_and_reachable(tmp_path):
    g = build_graph(make(tmp_path, APP))
    i = g.index
    assert set(g.matrices) == {"renders", "calls_hook", "imports", "tests"}
    assert g.matrices["renders"][i["src/A.tsx"], i["src/Provider.tsx"]] > 0
    assert g.matrices["renders"][i["src/A.tsx"], i["src/Card.tsx"]] > 0
    assert g.matrices["calls_hook"][i["src/A.tsx"], i["src/hooks/useFeed.ts"]] > 0
    assert g.matrices["imports"][i["src/Provider.tsx"], i["src/util.ts"]] > 0
    assert g.matrices["tests"][i["src/A.test.tsx"], i["src/A.tsx"]] > 0
    for k in ("renders", "calls_hook", "imports"):
        assert g.matrices[k][i["src/A.test.tsx"]].nnz == 0
    assert reachable(g, ["src/A.tsx"]) == {"src/A.tsx", "src/Provider.tsx", "src/Card.tsx", "src/hooks/useFeed.ts", "src/util.ts"}
    assert reachable(g, ["src/A.tsx"], kinds=("renders",)) == {"src/A.tsx", "src/Provider.tsx", "src/Card.tsx"}
    assert "src/E.tsx" not in reachable(g, ["src/A.test.tsx"])       # test edges are never followed
    assert reachable(g, ["nope.ts"]) == set()


def test_shared_and_exclusivity(tmp_path):
    g = build_graph(make(tmp_path, APP))
    reach = {n: reachable(g, [f"src/{n}.tsx"]) for n in "ABCD"}
    assert SHARED_THRESHOLD == 0.30
    assert shared(reach) == {"src/Provider.tsx", "src/util.ts"}       # 4/4; Card and useFeed 1/4 = 25% stay below 30%
    ex = exclusivity(reach)
    assert ex["src/Provider.tsx"] == 0
    assert math.isclose(ex["src/Card.tsx"], math.log(4))
    assert ex["src/util.ts"] == 0
    assert "src/E.tsx" not in ex


def test_shared_threshold_is_strict():
    reach = {i: {"p"} | ({"q"} if i < 3 else set()) for i in range(10)}   # q is reached by exactly 30%
    assert shared(reach) == {"p"}


NAV = {
    "src/Nav.tsx": "import {S1} from './S1'\nimport {S2} from './S2'\n"
                   "const Tabs = () => <><S1/><S2/></>\nexport const navigate = () => 1\n"
                   "export const Nav = () => <Tabs/>",
    "src/S1.tsx": "import {fmt} from './util'\nexport const S1 = () => <p>{fmt(1)}</p>",
    "src/S2.tsx": "export const S2 = () => <p>two</p>",
    "src/util.ts": "import {navigate} from './Nav'\nexport const fmt = (x) => navigate()",
}


def test_router_stop_and_navigators(tmp_path):
    g = build_graph(make(tmp_path, NAV))
    eps = [EntryPoint("react-navigation", "S1", "src/S1.tsx", "src/Nav.tsx", 1),
           EntryPoint("react-navigation", "S2", "src/S2.tsx", "src/Nav.tsx", 2),
           EntryPoint("react-navigation", "Tabs", "src/Nav.tsx", "src/Nav.tsx", 3),
           EntryPoint("react-navigation", "Ghost", None, "src/Nav.tsx", 4)]
    assert router_files(eps) == {"src/Nav.tsx"}
    assert reachable(g, ["src/S1.tsx"], stop={"src/Nav.tsx"}) == {"src/S1.tsx", "src/util.ts", "src/Nav.tsx"}   # Nav included
    assert reachable(g, ["src/Nav.tsx"], stop={"src/Nav.tsx"}) >= {"src/S1.tsx", "src/S2.tsx"}
    assert "src/S2.tsx" not in reachable(g, ["src/S1.tsx"], stop={"src/Nav.tsx"})
    assert "src/S2.tsx" in reachable(g, ["src/S1.tsx"])                  # without the stop it leaks


def test_file_based_has_no_router_files():
    eps = [EntryPoint("nextjs-app", "/", "app/page.tsx", "app/page.tsx", 1)]
    assert router_files(eps) == set()


# ---------------------------------------------------------------- Platform variants are one node
VARIANTS = {
    "src/a.ts": "export const a = 1",
    "src/b.ts": "export const b = 1",
    "src/List.tsx": "import {a} from './a'\nexport const List = () => <p>{a}</p>",
    "src/List.web.tsx": "import {b} from './b'\nexport const List = () => <p>{b}</p>",
    "src/List.test.tsx": "import {List} from './List'",
    "src/Only.web.tsx": "export const Only = () => <p>web</p>",
    "src/Only.native.tsx": "export const Only = () => <p>native</p>",
    "src/feat/index.web.tsx": "export const Feat = () => <p>feat</p>",
    "src/S.tsx": "import {List} from './List'\nimport {Only} from './Only'\nimport {Feat} from './feat'\n"
                 "export const S = () => <><List/><Only/><Feat/></>",
}


def test_platform_variants_are_one_node(tmp_path):
    g = build_graph(make(tmp_path, VARIANTS))
    assert "src/List.web.tsx" not in g.index and "src/List.tsx" in g.index           # the unsuffixed file is the node path
    assert g.node("src/List.web.tsx") == "src/List.tsx" == g.node("src/List.tsx")
    assert g.node("src/Only.web.tsx") == g.node("src/Only.native.tsx") == "src/Only.native.tsx"   # first in sort order
    assert g.node("src/feat/index.web.tsx") == "src/feat/index.web.tsx"
    assert g.node("src/List.test.tsx") == "src/List.test.tsx" and "src/List.test.tsx" in g.index   # not a variant
    r = reachable(g, ["src/S.tsx"])
    assert {"src/a.ts", "src/b.ts", "src/List.tsx", "src/Only.native.tsx", "src/feat/index.web.tsx"} <= r
    assert reachable(g, ["src/List.web.tsx"]) == reachable(g, ["src/List.tsx"]) == {"src/List.tsx", "src/a.ts", "src/b.ts"}
    assert g.matrices["renders"][g.index["src/List.tsx"], g.index["src/List.tsx"]] == 0     # no self-edge


def test_variant_strings_are_the_union(tmp_path):
    fs = make(tmp_path, {"src/X.tsx": "export const X = () => <p>base text</p>",
                         "src/X.web.tsx": "export const X = () => <p>web text</p>"})
    g = build_graph(fs)
    assert {s[0] for s in g.info("src/X.web.tsx").strings} == {"base text", "web text"}


def test_variant_router_and_screen_keep_their_roles(tmp_path):
    files = {k: v for k, v in NAV.items()}
    files["src/Nav.web.tsx"] = "export const NavWeb = () => 1"                 # a variant of the router file
    files["src/S1.web.tsx"] = "import {S2} from './S2'\nexport const S1 = () => <S2/>"   # a variant of a screen
    g = build_graph(make(tmp_path, files))
    eps = [EntryPoint("react-navigation", "S1", "src/S1.web.tsx", "src/Nav.web.tsx", 1),
           EntryPoint("react-navigation", "S2", "src/S2.tsx", "src/Nav.web.tsx", 2),
           EntryPoint("react-navigation", "Tabs", "src/Nav.web.tsx", "src/Nav.web.tsx", 3)]
    assert router_files(eps) == {"src/Nav.web.tsx"}
    stop = router_files(eps)
    s1 = reachable(g, ["src/S1.web.tsx"], stop=stop)
    assert {"src/S1.tsx", "src/S2.tsx", "src/util.ts", "src/Nav.tsx"} <= s1          # both S1 files walked; Nav entered
    assert "src/S1.tsx" not in reachable(g, ["src/S2.tsx"], stop=stop)               # the router stops the walk
