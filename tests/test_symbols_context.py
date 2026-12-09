"""Three edges that, when missing, made one Grafana screen reach every symbol.

1. Reading a React context reaches what the provider's `value=` expression uses, not everything the provider component
   mentions.
2. A class method is its own unit (`Class.method`); it is reached when its class is reached and a reached unit accesses
   that property name (`x.method`, `x?.method`, `x['method']`). The class unit is its constructor, fields and
   `extends` clause. React lifecycle methods are reached with their class.
3. A registry (a top-level object literal with at least 8 entries whose values are names or functions) is a lookup table:
   only the entries accessed by name are reached (a computed key now reaches every entry through conditional steps).
"""
from test_symbols import make


def seen_of(tmp_path, files, start):
    g, sym = make(tmp_path, files)
    seen = set()
    files_reached = sym.reach([start], seen_out=seen)
    return files_reached, {f"{n}#{m}" for n, m in seen if m}


# ---------------------------------------------------------------- 1. context
def test_reading_a_context_does_not_reach_what_the_provider_component_renders_or_routes(tmp_path):
    files = {"src/ctx.ts": "import {createContext} from 'react'\nexport const Ctx = createContext(null)\n"
                           "export const useApp = () => React.useContext(Ctx)",
             "src/App.tsx": "import {Ctx} from './ctx'\nimport {getRoutes} from './routes'\nimport {Shell} from './Shell'\n"
                            "export function App({context}) {\n"
                            "  const routes = getRoutes()\n"
                            "  return <Ctx.Provider value={context}><Shell routes={routes.map(r => r)}/></Ctx.Provider> }",
             "src/routes.ts": "import {Other} from './Other'\nexport const getRoutes = () => [Other]",
             "src/Other.tsx": "export const Other = () => <p/>",
             "src/Shell.tsx": "export const Shell = () => <p/>",
             "src/S.tsx": "import {useApp} from './ctx'\nexport const S = () => { useApp(); return null }"}
    r, _ = seen_of(tmp_path, files, "src/S.tsx")
    assert "src/routes.ts" not in r and "src/Other.tsx" not in r and "src/Shell.tsx" not in r


def test_a_context_value_reaches_the_locals_it_is_built_from(tmp_path):
    files = {"src/ctx.tsx": "import {createContext, useMemo} from 'react'\nimport {makeApi} from './api'\nimport {other} from './other'\n"
                            "const Ctx = createContext(null)\nexport const useApi = () => React.useContext(Ctx)\n"
                            "export function Prov({children}) { const api = useMemo(() => makeApi(), []); other()\n"
                            "  return <Ctx.Provider value={{api}}>{children}</Ctx.Provider> }",
             "src/api.ts": "export const makeApi = () => 1", "src/other.ts": "export const other = () => 1",
             "src/S.tsx": "import {useApi} from './ctx'\nexport const S = () => { useApi(); return null }"}
    r, _ = seen_of(tmp_path, files, "src/S.tsx")
    assert "src/api.ts" in r and "src/other.ts" not in r


# ---------------------------------------------------------------- 2. class methods
SRV = {"src/srv.ts": "import {light} from './light'\nimport {heavy} from './heavy'\nimport {boot} from './boot'\n"
                     "export class Srv {\n  cur = null\n  constructor() { boot() }\n"
                     "  getCurrent() { return light(this.cur) }\n  create() { return heavy() }\n}\n"
                     "const srv = new Srv()\nexport const getSrv = () => srv",
       "src/light.ts": "export const light = (x) => x", "src/heavy.ts": "export const heavy = () => 1",
       "src/boot.ts": "export const boot = () => 1"}


def test_calling_one_method_reaches_that_method_and_the_constructor_but_not_the_others(tmp_path):
    files = dict(SRV, **{"src/S.ts": "import {getSrv} from './srv'\nexport const S = () => getSrv().getCurrent()"})
    r, seen = seen_of(tmp_path, files, "src/S.ts")
    assert {"src/srv.ts#Srv", "src/srv.ts#Srv.getCurrent"} <= seen and "src/srv.ts#Srv.create" not in seen
    assert "src/light.ts" in r and "src/boot.ts" in r and "src/heavy.ts" not in r


def test_a_method_name_used_somewhere_does_not_reach_a_class_that_is_not_reached(tmp_path):
    files = dict(SRV, **{"src/S.ts": "export const S = (x) => x.create()"})
    _, seen = seen_of(tmp_path, files, "src/S.ts")
    assert not any(s.startswith("src/srv.ts") for s in seen)


def test_the_order_does_not_matter_a_name_seen_before_the_class_is_reached_still_counts(tmp_path):
    files = dict(SRV, **{"src/S.ts": "import {getSrv} from './srv'\nconst early = (x) => x.create()\n"
                                     "export const S = () => { early(1); return getSrv() }"})
    r, seen = seen_of(tmp_path, files, "src/S.ts")
    assert "src/srv.ts#Srv.create" in seen and "src/heavy.ts" in r


def test_this_calls_inside_a_reached_method_reach_the_methods_they_name(tmp_path):
    files = {"src/k.ts": "import {a} from './a'\nimport {b} from './b'\nexport class K {\n"
                         "  run() { return this.step() }\n  step = () => a()\n  unused() { return b() }\n}",
             "src/a.ts": "export const a = () => 1", "src/b.ts": "export const b = () => 1",
             "src/S.ts": "import {K} from './k'\nexport const S = () => new K().run()"}
    r, seen = seen_of(tmp_path, files, "src/S.ts")
    assert "src/k.ts#K.step" in seen and "src/a.ts" in r and "src/b.ts" not in r


def test_a_react_class_component_reaches_its_render_and_lifecycle_methods(tmp_path):
    files = {"src/C.tsx": "import {Body} from './Body'\nimport {load} from './load'\nimport {x} from './x'\n"
                          "export class C extends React.Component {\n  componentDidMount() { load() }\n"
                          "  render() { return <Body/> }\n  helper() { return x }\n}",
             "src/Body.tsx": "export const Body = () => <p/>", "src/load.ts": "export const load = () => 1",
             "src/x.ts": "export const x = 1",
             "src/S.tsx": "import {C} from './C'\nexport const S = () => <C/>"}
    r, _ = seen_of(tmp_path, files, "src/S.tsx")
    assert "src/Body.tsx" in r and "src/load.ts" in r and "src/x.ts" not in r


def test_an_inherited_method_is_reached_through_the_subclass(tmp_path):
    files = {"src/base.ts": "import {a} from './a'\nexport class Base { shared() { return a() } }",
             "src/sub.ts": "import {Base} from './base'\nexport class Sub extends Base { own() { return 1 } }",
             "src/a.ts": "export const a = () => 1",
             "src/S.ts": "import {Sub} from './sub'\nexport const S = () => new Sub().shared()"}
    r, seen = seen_of(tmp_path, files, "src/S.ts")
    assert "src/base.ts#Base.shared" in seen and "src/a.ts" in r and "src/sub.ts#Sub.own" not in seen


def test_a_screen_file_starts_from_its_class_methods_too(tmp_path):
    files = {"src/a.ts": "export const a = () => 1",
             "src/S.tsx": "import {a} from './a'\nexport class S extends React.Component { onClick = () => a()\n render() { return null } }"}
    r, _ = seen_of(tmp_path, files, "src/S.tsx")
    assert "src/a.ts" in r


# ---------------------------------------------------------------- 3. registries
REG = {"src/reg.ts": "\n".join(f"import {{p{i}}} from './p{i}'" for i in range(8)) + "\n"
                     "export const table = {" + ", ".join(f"'core:p{i}': p{i}" for i in range(7)) + ", named: p7}",
       **{f"src/p{i}.ts": f"export const p{i} = () => {i}" for i in range(8)}}


def test_a_registry_looked_up_by_a_computed_key_reaches_its_entries_only_through_conditional_steps(tmp_path):
    """Every entry is kept, each step conditional (tests/test_keep_and_tag.py). A walk
    that skips conditional steps still reaches none of them."""
    from test_symbols import make
    g, sym = make(tmp_path, dict(REG, **{"src/S.ts": "import {table} from './reg'\nexport const S = (k) => table[k]()"}))
    assert {f"src/p{i}.ts" for i in range(8)} <= sym.reach(["src/S.ts"])
    assert not any(f"src/p{i}.ts" in sym.reach(["src/S.ts"], skip={"conditional"}) for i in range(8))


def test_a_registry_entry_accessed_by_name_or_literal_key_is_reached(tmp_path):
    files = dict(REG, **{"src/S.ts": "import {table} from './reg'\nexport const S = () => [table.named(), table['core:p0']()]"})
    r, _ = seen_of(tmp_path, files, "src/S.ts")
    assert "src/p7.ts" in r and "src/p0.ts" in r and "src/p1.ts" not in r


def test_a_small_object_is_not_a_registry(tmp_path):
    files = {"src/o.ts": "import {a} from './a'\nimport {b} from './b'\nexport const o = {a, b}",
             "src/a.ts": "export const a = 1", "src/b.ts": "export const b = 1",
             "src/S.ts": "import {o} from './o'\nexport const S = (k) => o[k]"}
    r, _ = seen_of(tmp_path, files, "src/S.ts")
    assert "src/a.ts" in r and "src/b.ts" in r


# ---------------------------------------------------------------- 2b. which class a method call goes to
def test_a_typed_singleton_getter_resolves_the_method_through_the_type_annotation(tmp_path):
    files = {"src/srv.ts": "import {light} from './light'\nimport {heavy} from './heavy'\n"
                           "export class Srv { getCurrent() { return light() }\n create() { return heavy() } }\n"
                           "let srv: Srv\nexport const setSrv = (s: Srv) => { srv = s }\nexport const getSrv = () => srv",
             "src/light.ts": "export const light = () => 1", "src/heavy.ts": "export const heavy = () => 1",
             "src/S.ts": "import {getSrv} from './srv'\nexport const S = () => { const s = getSrv(); return s.getCurrent() }"}
    r, seen = seen_of(tmp_path, files, "src/S.ts")
    assert "src/srv.ts#Srv.getCurrent" in seen and "src/light.ts" in r and "src/heavy.ts" not in r


def test_a_getter_typed_by_an_interface_reaches_the_class_that_implements_it(tmp_path):
    files = {"src/api.ts": "export interface Api { load(): number }\nlet impl: Api\nexport function getApi(): Api { return impl }",
             "src/impl.ts": "import {type Api} from './api'\nimport {a} from './a'\nexport class Impl implements Api { load() { return a() } }",
             "src/a.ts": "export const a = () => 1",
             "src/S.ts": "import {getApi} from './api'\nexport const S = () => getApi().load()"}
    r, seen = seen_of(tmp_path, files, "src/S.ts")
    assert "src/impl.ts#Impl.load" in seen and "src/a.ts" in r


def test_an_unknown_receiver_matching_a_name_an_object_literal_also_defines_is_kept_and_tagged(tmp_path):
    """The method is reached, and the step is conditional, `receiver unknown: .create (...)`."""
    from test_symbols import make
    files = dict(SRV, **{"src/theme.ts": "export const makeTheme = () => ({transitions: {create: () => 'x'}})",
                         "src/S.ts": "import {getSrv} from './srv'\nexport const styles = (theme) => theme.transitions.create()\n"
                                     "export const S = () => getSrv().getCurrent()"})
    r, seen = seen_of(tmp_path, files, "src/S.ts")
    assert "src/srv.ts#Srv.getCurrent" in seen and "src/srv.ts#Srv.create" in seen and "src/heavy.ts" in r
    g, sym = make(tmp_path / "k", files)
    step = ((g.node("src/srv.ts"), "Srv"), (g.node("src/srv.ts"), "Srv.create"))
    assert sym.edge_kind(*step) == "conditional"


def test_this_resolves_to_the_own_class_not_another_class_with_the_same_method_name(tmp_path):
    files = {"src/k.ts": "import {a} from './a'\nexport class K { run() { return this.step() }\n step() { return a() } }",
             "src/o.ts": "import {b} from './b'\nexport class O { step() { return b() } }",
             "src/a.ts": "export const a = () => 1", "src/b.ts": "export const b = () => 1",
             "src/S.ts": "import {K} from './k'\nimport {O} from './o'\nexport const S = () => [new K().run(), new O()]"}
    r, seen = seen_of(tmp_path, files, "src/S.ts")
    assert "src/k.ts#K.step" in seen and "src/o.ts#O.step" not in seen and "src/b.ts" not in r


def test_a_receiver_that_resolves_to_a_plain_function_or_object_never_matches_a_class_by_name(tmp_path):
    files = dict(SRV, **{"src/util.ts": "export const util = {x: 1}",
                         "src/S.ts": "import {getSrv} from './srv'\nimport {util} from './util'\n"
                                     "export const S = () => { getSrv(); return util.create() }"})
    _, seen = seen_of(tmp_path, files, "src/S.ts")
    assert "src/srv.ts#Srv.create" not in seen


def test_parents_out_says_which_unit_led_to_each_unit(tmp_path):
    files = dict(SRV, **{"src/S.ts": "import {getSrv} from './srv'\nexport const S = () => getSrv().getCurrent()"})
    g, sym = make(tmp_path, files)
    par = {}
    sym.reach(["src/S.ts"], parents_out=par)
    assert par[("src/srv.ts", "Srv.getCurrent")] == ("src/S.ts", "S") and par[("src/S.ts", "S")] is None


def test_edges_out_records_every_unit_that_leads_to_a_unit(tmp_path):
    files = dict(SRV, **{"src/A.ts": "import {getSrv} from './srv'\nexport const A = () => getSrv().getCurrent()",
                         "src/S.ts": "import {A} from './A'\nimport {getSrv} from './srv'\nexport const S = () => { A(); getSrv() }"})
    g, sym = make(tmp_path, files)
    edges = {}
    sym.reach(["src/S.ts"], edges_out=edges)
    into_getsrv = {a for a, bs in edges.items() if ("src/srv.ts", "getSrv") in bs}
    assert {("src/S.ts", "S"), ("src/A.ts", "A")} <= into_getsrv
    assert ("src/srv.ts", "Srv.getCurrent") in edges[("src/A.ts", "A")]


def test_a_method_called_on_a_default_exported_instance_is_reached(tmp_path):
    files = {"src/app.ts": "import {run} from './run'\nexport class G {\n  init() { run() }\n  other() {}\n}\nexport default new G()",
             "src/run.ts": "export const run = () => 1",
             "src/initApp.ts": "import app from './app'\nexport function initApp() { app.init() }"}
    _, seen = seen_of(tmp_path, files, "src/initApp.ts")
    assert "src/app.ts#G.init" in seen and "src/run.ts#run" in seen and "src/app.ts#G.other" not in seen


# ---------------------------------------------------------------- this.field.m() through the field's type
MODEL = {"src/model.ts": "import {heavy} from './heavy'\nexport class DashboardModel { getVariables() { return heavy() } }",
         "src/other.ts": "import {light} from './light'\nexport class Other { getVariables() { return light() } }",
         "src/heavy.ts": "export const heavy = () => 1", "src/light.ts": "export const light = () => 1",
         "src/uses.ts": "import {DashboardModel} from './model'\nimport {Other} from './other'\nexport const both = [DashboardModel, Other]"}


def test_a_typed_field_resolves_the_method_of_its_class(tmp_path):
    files = dict(MODEL, **{"src/S.ts": "import {type DashboardModel} from './model'\nimport {both} from './uses'\n"
                                       "export class Migrator {\n  dashboard: DashboardModel\n"
                                       "  run() { both; return this.dashboard.getVariables() }\n}\n"
                                       "export const S = () => new Migrator().run()"})
    r, seen = seen_of(tmp_path, files, "src/S.ts")
    assert "src/model.ts#DashboardModel.getVariables" in seen and "src/heavy.ts" in r
    assert "src/other.ts#Other.getVariables" not in seen                      # no guess: the type says which class


def test_a_constructor_parameter_property_and_an_assignment_give_the_field_type(tmp_path):
    for i, ctor in enumerate(("constructor(private dashboard: DashboardModel) {}",
                              "constructor(d: DashboardModel) { this.dashboard = d }")):
        files = dict(MODEL, **{"src/S.ts": "import {type DashboardModel} from './model'\nimport {both} from './uses'\n"
                                           f"export class Migrator {{\n  {ctor}\n"
                                           "  run() { both; return this.dashboard.getVariables() }\n}\n"
                                           "export const S = () => new Migrator().run()"})
        _, seen = seen_of(tmp_path / str(i), files, "src/S.ts")
        assert "src/model.ts#DashboardModel.getVariables" in seen and "src/other.ts#Other.getVariables" not in seen


def test_an_untyped_field_still_falls_back_to_the_tagged_guess(tmp_path):
    files = dict(MODEL, **{"src/S.ts": "import {both} from './uses'\nexport class Migrator {\n"
                                       "  run() { both; return this.thing.getVariables() }\n}\n"
                                       "export const S = () => new Migrator().run()"})
    _, seen = seen_of(tmp_path, files, "src/S.ts")
    assert "src/model.ts#DashboardModel.getVariables" in seen and "src/other.ts#Other.getVariables" in seen


def test_a_field_typed_as_a_base_class_also_reaches_subclass_overrides(tmp_path):
    files = {"src/base.ts": "export class Api { query() { return 1 } }",
             "src/impl.ts": "import {Api} from './base'\nimport {heavy} from './heavy'\nexport class Loki extends Api { query() { return heavy() } }",
             "src/heavy.ts": "export const heavy = () => 1",
             "src/reg.ts": "import {Loki} from './impl'\nexport const all = [Loki]",
             "src/S.ts": "import {type Api} from './base'\nimport {all} from './reg'\n"
                         "export class Runner {\n  constructor(private ds: Api) {}\n  run() { all; return this.ds.query() }\n}\n"
                         "export const S = (a) => new Runner(a).run()"}
    r, seen = seen_of(tmp_path, files, "src/S.ts")
    assert "src/base.ts#Api.query" in seen and "src/impl.ts#Loki.query" in seen and "src/heavy.ts" in r
