"""Edge gaps found by comparing against scip-typescript on Bluesky.

1. Static factories: `export const logger = Logger.create()` makes `logger` a Logger, through `create`'s return.
2. Namespace members: a name that stands for a module namespace (`import * as L`, or a named import of
   `export * as tokens`) used only as `L.a` / `<L.A.B>` reaches the members used, through nested namespaces, not every
   export. Passed as a value, it still reaches everything.
"""
from test_symbols import make


def edges(tmp_path, files, unit):
    _, sym = make(tmp_path, files)
    node, name = unit.split("#")
    return {f"{n}#{m}" for n, m in sym.edge_targets((node, name))}, sym


# ---------------------------------------------------------------- 1. static factories
LOGGER = {"src/logger.ts": "import {send} from './send'\n"
                           "export class Logger {\n  static create(ctx) { return new Logger(ctx) }\n"
                           "  constructor(ctx) { this.ctx = ctx }\n  error(m) { send(m) }\n}\n"
                           "export const logger = Logger.create('default')",
          "src/send.ts": "export const send = (m) => m"}


def test_a_method_on_an_instance_made_by_a_static_factory_resolves_to_its_class(tmp_path):
    files = dict(LOGGER, **{"src/Login.tsx": "import {logger} from './logger'\n"
                                             "export function Login() { logger.error('x'); return null }"})
    got, _ = edges(tmp_path, files, "src/Login.tsx#Login")
    assert "src/logger.ts#Logger.error" in got


def test_a_factory_that_returns_a_local_follows_the_local_to_its_new(tmp_path):
    files = {"src/logger.ts": "export class Logger {\n  static create() { const l = new Logger(); l.init(); return l }\n"
                              "  init() {}\n  error(m) { return m }\n}\nexport const logger = Logger.create()",
             "src/S.ts": "import {logger} from './logger'\nexport const S = () => logger.error('x')"}
    got, _ = edges(tmp_path, files, "src/S.ts#S")
    assert "src/logger.ts#Logger.error" in got


def test_a_factory_with_a_return_type_uses_the_annotation(tmp_path):
    files = {"src/api.ts": "export class Api { get() { return 1 } }\n"
                           "export class Maker { static make(): Api { return build() } }\n"
                           "export const api = Maker.make()",
             "src/S.ts": "import {api} from './api'\nexport const S = () => api.get()"}
    got, _ = edges(tmp_path, files, "src/S.ts#S")
    assert "src/api.ts#Api.get" in got


def test_a_call_on_a_local_or_parameter_is_still_an_unknown_receiver(tmp_path):
    files = dict(LOGGER, **{"src/S.ts": "export const S = (svc) => svc.create().error('x')"})
    got, sym = edges(tmp_path, files, "src/S.ts#S")
    assert "src/logger.ts#Logger.error" not in got
    assert "error" in sym._decl(("src/S.ts", "S")).props                      # kept as the tagged by-name guess


# ---------------------------------------------------------------- 2. namespace members
ALF = {"src/alf/index.ts": "export * as tokens from './tokens'\nexport {atoms} from './atoms'",
       "src/alf/tokens.ts": "export const borderRadius = {md: 4}\nexport const color = {a: 1}\nexport const gradients = {}",
       "src/alf/atoms.ts": "export const atoms = {}"}


def test_a_named_import_of_a_namespace_reexport_reaches_only_the_members_used(tmp_path):
    files = dict(ALF, **{"src/E.tsx": "import {tokens} from './alf'\n"
                                      "export const E = () => <div style={{r: tokens.borderRadius.md}}/>"})
    got, _ = edges(tmp_path, files, "src/E.tsx#E")
    assert "src/alf/tokens.ts#borderRadius" in got
    assert "src/alf/tokens.ts#color" not in got and "src/alf/tokens.ts#gradients" not in got


def test_a_namespace_passed_as_a_value_still_reaches_every_export(tmp_path):
    files = dict(ALF, **{"src/E.tsx": "import {tokens} from './alf'\nexport const E = () => use(tokens)"})
    got, _ = edges(tmp_path, files, "src/E.tsx#E")
    assert {"src/alf/tokens.ts#borderRadius", "src/alf/tokens.ts#color", "src/alf/tokens.ts#gradients"} <= got


LAYOUT = {"src/Layout/index.ts": "export * as Header from './Header'\nexport {Screen} from './Screen'",
          "src/Layout/Header.tsx": "export const Outer = () => null\nexport const Slot = () => null\n"
                                   "export const MenuButton = () => null\nexport const BackButton = () => null",
          "src/Layout/Screen.tsx": "export const Screen = () => null"}


def test_nested_namespace_jsx_reaches_only_the_components_rendered(tmp_path):
    files = dict(LAYOUT, **{"src/H.tsx": "import * as Layout from './Layout'\n"
                                         "export const H = () => <Layout.Header.Outer><Layout.Header.Slot/></Layout.Header.Outer>"})
    got, _ = edges(tmp_path, files, "src/H.tsx#H")
    assert {"src/Layout/Header.tsx#Outer", "src/Layout/Header.tsx#Slot"} <= got
    assert "src/Layout/Header.tsx#MenuButton" not in got and "src/Layout/Header.tsx#BackButton" not in got


def test_a_plain_namespace_member_is_unchanged(tmp_path):
    files = dict(LAYOUT, **{"src/H.tsx": "import * as Layout from './Layout'\nexport const H = () => <Layout.Screen/>"})
    got, _ = edges(tmp_path, files, "src/H.tsx#H")
    assert "src/Layout/Screen.tsx#Screen" in got and "src/Layout/Header.tsx#Outer" not in got
