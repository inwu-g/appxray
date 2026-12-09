"""Symbol-level reachability. A walk follows imported *names*, not whole files."""
import subprocess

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
    return g, build_symbols(tmp_path, g)


def reach(tmp_path, files, start):
    g, sym = make(tmp_path, files)
    return sym.reach([start])


def test_importing_a_hook_does_not_reach_a_component_in_the_same_file(tmp_path):
    files = {"src/mix.tsx": "import {Heavy} from './Heavy'\nexport function useThing() { return 1 }\n"
                            "export const Panel = () => <Heavy/>",
             "src/Heavy.tsx": "export const Heavy = () => <p/>",
             "src/S.tsx": "import {useThing} from './mix'\nexport const S = () => { useThing(); return null }"}
    g, sym = make(tmp_path, files)
    assert "src/Heavy.tsx" in build_graph(scan_repo(tmp_path)).paths                       # precondition: file-level would reach it
    from appxray.graph import reachable
    assert "src/Heavy.tsx" in reachable(g, ["src/S.tsx"])
    r = sym.reach(["src/S.tsx"])
    assert r == {"src/S.tsx", "src/mix.tsx"}                                                 # mix.tsx is reached, Heavy is not


def test_named_renamed_default_and_local_export_forms(tmp_path):
    files = {"src/a.ts": "export const a1 = 1\nexport const a2 = 2",
             "src/b.ts": "import {b1} from './bdep'\nimport {b2} from './b2dep'\nfunction local() { return b1 }\n"
                         "export {local as renamed}\nexport const other = b2",
             "src/bdep.ts": "export const b1 = 1", "src/b2dep.ts": "export const b2 = 1",
             "src/c.ts": "import {c1} from './cdep'\nexport default function Cmp() { return c1 }",
             "src/cdep.ts": "export const c1 = 1",
             "src/d.ts": "import {d1} from './ddep'\nconst D = () => d1\nexport default D",
             "src/ddep.ts": "export const d1 = 1",
             "src/e.ts": "import {e1} from './edep'\nexport default () => e1",
             "src/edep.ts": "export const e1 = 1",
             "src/S.ts": "import {a1 as x} from './a'\nimport {renamed} from './b'\nimport C from './c'\nimport D from './d'\n"
                         "import E from './e'\nexport const S = [x, renamed, C, D, E]"}
    r = reach(tmp_path, files, "src/S.ts")
    assert r == {"src/S.ts", "src/a.ts", "src/b.ts", "src/bdep.ts", "src/c.ts", "src/cdep.ts", "src/d.ts", "src/ddep.ts",
                 "src/e.ts", "src/edep.ts"}                                                  # a2 and `other` (b2dep) are not used
    assert "src/b2dep.ts" not in r


def test_barrels_are_passed_through_and_count_as_reached(tmp_path):
    files = {"src/lib/x.ts": "import {xd} from './xdep'\nexport const x = xd", "src/lib/xdep.ts": "export const xd = 1",
             "src/lib/y.ts": "import {yd} from './ydep'\nexport const y = yd", "src/lib/ydep.ts": "export const yd = 1",
             "src/lib/z.ts": "import {zd} from './zdep'\nexport const z = zd", "src/lib/zdep.ts": "export const zd = 1",
             "src/lib/inner.ts": "export * from './y'\nexport * from './z'",
             "src/lib/index.ts": "export {x} from './x'\nexport {y as why} from './inner'\nexport * from './inner'",
             "src/S.ts": "import {x, why} from './lib'\nexport const S = [x, why]"}
    r = reach(tmp_path, files, "src/S.ts")
    assert r == {"src/S.ts", "src/lib/index.ts", "src/lib/inner.ts", "src/lib/x.ts", "src/lib/xdep.ts", "src/lib/y.ts",
                 "src/lib/ydep.ts"}                                                          # z (and its dep) are never named
    assert "src/lib/z.ts" not in r


def test_namespace_import_follows_members_used_or_all_when_passed_as_a_value(tmp_path):
    lib = {"src/lib.ts": "import {u1} from './u1'\nimport {u2} from './u2'\nexport const m1 = u1\nexport const m2 = u2",
           "src/u1.ts": "export const u1 = 1", "src/u2.ts": "export const u2 = 1"}
    r = reach(tmp_path / "a", {**lib, "src/S.ts": "import * as L from './lib'\nexport const S = L.m1"}, "src/S.ts")
    assert "src/u1.ts" in r and "src/u2.ts" not in r
    r = reach(tmp_path / "b", {**lib, "src/S.ts": "import * as L from './lib'\nconsole.log(L)\nexport const S = L.m1"}, "src/S.ts")
    assert {"src/u1.ts", "src/u2.ts"} <= r                                                   # passed as a value: all exports


def test_dynamic_import_and_require_follow_all_exports_and_a_bare_import_follows_top_level_statements(tmp_path):
    files = {"src/lib.ts": "import {u1} from './u1'\nimport {u2} from './u2'\nexport const m1 = u1\nexport const m2 = u2",
             "src/u1.ts": "export const u1 = 1", "src/u2.ts": "export const u2 = 1",
             "src/side.ts": "import {s1} from './s1'\nimport {s2} from './s2'\nconsole.log(s1)\nexport const unused = s2",
             "src/s1.ts": "export const s1 = 1", "src/s2.ts": "export const s2 = 1",
             "src/S.ts": "export const S = () => import('./lib')\n",
             "src/R.ts": "const lib = require('./lib')\nexport const R = lib",
             "src/B.ts": "import './side'\nexport const B = 1"}
    g, sym = make(tmp_path, files)
    assert {"src/u1.ts", "src/u2.ts"} <= sym.reach(["src/S.ts"])
    assert {"src/u1.ts", "src/u2.ts"} <= sym.reach(["src/R.ts"])
    rb = sym.reach(["src/B.ts"])
    assert "src/side.ts" in rb and "src/s1.ts" in rb and "src/s2.ts" not in rb            # only the top-level statement runs


def test_top_level_statements_run_when_their_file_is_reached(tmp_path):
    files = {"src/reg.ts": "import {init} from './init'\nexport const tag = 1\ninit()", "src/init.ts": "export const init = () => 1",
             "src/S.ts": "import {tag} from './reg'\nexport const S = tag"}
    assert reach(tmp_path, files, "src/S.ts") == {"src/S.ts", "src/reg.ts", "src/init.ts"}


def test_a_cycle_ends(tmp_path):
    files = {"src/a.ts": "import {b} from './b'\nexport const a = () => b()", "src/b.ts": "import {a} from './a'\nexport const b = () => a()"}
    assert reach(tmp_path, files, "src/a.ts") == {"src/a.ts", "src/b.ts"}


def test_a_type_only_use_makes_no_edge(tmp_path):
    files = {"src/t.ts": "export type T = {a: number}\nexport const t = 1",
             "src/k.ts": "export interface K {a: number}\nexport const k = 1",
             "src/only.ts": "export class Only {}",
             "src/S.ts": "import type {T} from './t'\nimport {Only} from './only'\nimport {type K} from './k'\n"
                         "export const f = (x: Only, y: T, z: K): number => 1"}                # Only is imported without `type`, used only as a type
    r = reach(tmp_path, files, "src/S.ts")
    assert r == {"src/S.ts"}
    assert "src/only.ts" in make(tmp_path / "x", files)[0].paths                              # precondition: the file exists in the graph


def test_context_reaches_the_provider_logic_but_not_what_the_provider_renders(tmp_path):
    files = {"src/session/ctx.tsx": "import {createContext, useContext, useReducer} from 'react'\n"
                                    "import {reducer} from './reducer'\nimport {Dialog} from './Dialog'\n"
                                    "const Ctx = createContext(null)\n"
                                    "export function useSession() { return useContext(Ctx) }\n"
                                    "export function Provider({children}) { const [s] = useReducer(reducer, 0)\n"
                                    "  return <Ctx.Provider value={s}>{children}<Dialog/></Ctx.Provider> }",
             "src/session/reducer.ts": "import {tool} from './tool'\nexport const reducer = (s) => tool(s)",
             "src/session/tool.ts": "export const tool = (s) => s",
             "src/session/Dialog.tsx": "import {deep} from './deep'\nexport const Dialog = () => <p>{deep}</p>",
             "src/session/deep.ts": "export const deep = 1",
             "src/S.tsx": "import {useSession} from './session/ctx'\nexport const S = () => { useSession(); return null }"}
    r = reach(tmp_path, files, "src/S.tsx")
    assert "src/session/reducer.ts" in r and "src/session/tool.ts" in r                      # the provider's state and logic
    assert "src/session/Dialog.tsx" not in r and "src/session/deep.ts" not in r              # what it renders does not count


def test_context_with_the_provider_in_another_file_behind_a_barrel_and_value_form(tmp_path):
    files = {"src/state/ctx.ts": "import {createContext} from 'react'\nexport const Ctx = createContext<number>(0)\n"
                                 "export const useVal = () => React.useContext(Ctx)",
             "src/state/index.ts": "export * from './ctx'",
             "src/state/Prov.tsx": "import {Ctx} from './index'\nimport {logic} from './logic'\nimport {Panel} from './Panel'\n"
                                   "export const Prov = () => <Ctx value={logic()}><Panel/></Ctx>",
             "src/state/logic.ts": "export const logic = () => 1", "src/state/Panel.tsx": "export const Panel = () => <p/>",
             "src/S.tsx": "import {useVal} from './state'\nexport const S = () => { useVal(); return null }"}
    r = reach(tmp_path, files, "src/S.tsx")
    assert "src/state/logic.ts" in r and "src/state/Panel.tsx" not in r
    assert "src/state/index.ts" in r                                                         # the barrel passed through counts as reached


def test_a_helper_importing_navigate_from_the_router_does_not_reach_the_other_screens(tmp_path):
    files = {"src/Nav.tsx": "import {S1} from './S1'\nimport {S2} from './S2'\n"
                            "export const navigate = () => 1\nexport const Nav = () => <><S1/><S2/></>",
             "src/util.ts": "import {navigate} from './Nav'\nexport const go = () => navigate()",
             "src/S1.tsx": "import {go} from './util'\nexport const S1 = () => { go(); return null }",
             "src/S2.tsx": "export const S2 = () => <p/>"}
    r = reach(tmp_path, files, "src/S1.tsx")
    assert r == {"src/S1.tsx", "src/util.ts", "src/Nav.tsx"} and "src/S2.tsx" not in r
    from appxray.graph import reachable
    assert "src/S2.tsx" in reachable(build_graph(scan_repo(tmp_path)), ["src/S1.tsx"])        # precondition: file-level leaks


def test_a_name_resolves_across_platform_variants(tmp_path):
    files = {"src/List.tsx": "import {a} from './a'\nexport const List = () => a", "src/List.web.tsx": "import {b} from './b'\nexport const List = () => b\n"
                             "export const WebOnly = () => b",
             "src/a.ts": "export const a = 1", "src/b.ts": "export const b = 1",
             "src/S.ts": "import {WebOnly} from './List'\nexport const S = WebOnly"}
    g, sym = make(tmp_path, files)
    assert g.node("src/List.web.tsx") == "src/List.tsx"                                      # precondition: one node
    assert sym.reach(["src/S.ts"]) >= {"src/List.tsx", "src/b.ts"}                           # the name lives in the web member of the node


def test_a_walk_starts_from_every_declaration_of_the_screen_node(tmp_path):
    files = {"src/S.tsx": "import {a} from './a'\nimport {b} from './b'\nimport {c} from './c'\n"
                          "export const meta = a\nexport const S = () => b\nconst unexported = c",
             "src/a.ts": "export const a = 1", "src/b.ts": "export const b = 1", "src/c.ts": "export const c = 1"}
    assert reach(tmp_path, files, "src/S.tsx") == {"src/S.tsx", "src/a.ts", "src/b.ts", "src/c.ts"}


def test_a_local_variable_does_not_count_as_a_use_of_an_import_with_the_same_name(tmp_path):
    files = {"src/a.ts": "export const data = 1", "src/S.ts": "import {data} from './a'\nexport const S = (data) => data + 1"}
    assert reach(tmp_path, files, "src/S.ts") == {"src/S.ts"}


def test_a_link_package_import_follows_the_exported_name(tmp_path):
    files = {"package.json": '{"dependencies": {"pkg": "link:./mods/pkg"}}',
             "mods/pkg/package.json": '{"name": "pkg", "main": "index.ts"}',
             "mods/pkg/index.ts": "export {one} from './one'\nexport {two} from './two'",
             "mods/pkg/one.ts": "export const one = 1", "mods/pkg/two.ts": "export const two = 1",
             "src/S.ts": "import {one} from 'pkg'\nexport const S = one"}
    r = reach(tmp_path, files, "src/S.ts")
    assert r == {"src/S.ts", "mods/pkg/index.ts", "mods/pkg/one.ts"}
