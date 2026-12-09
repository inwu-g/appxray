import subprocess

from appxray.scan_js import scan_repo


def make(tmp_path, files):
    for p, s in files.items():
        f = tmp_path / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(s)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path)
    return scan_repo(tmp_path)


def test_imports_aliases_and_barrels(tmp_path):
    fs = make(tmp_path, {
        "tsconfig.json": '{ // comment\n "compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["src/*"]},},\n}',
        "src/lib/price.ts": "export function price(x: number) { if (x > 1) { return x * 2 } return x }",
        "src/lib/tax.ts": "export const tax = 3",
        "src/lib/index.ts": "export * from './price'\nexport { tax as vat } from './tax'",
        "src/ui/Cart.tsx": "import React from 'react'\nimport { price, vat } from '@/lib'\n"
                           "export function Cart() { return <div>{price(vat)}</div> }",
        "src/server/route.ts": "import { NextResponse } from 'next/server'\nimport { price } from '../lib/price.js'\n"
                               "export async function GET() { return NextResponse.json(price(1)) }",
        "src/lib/price.test.ts": "import { price } from './price'\n",
    })
    by = {f.path: f for f in fs}
    cart, route = by["src/ui/Cart.tsx"], by["src/server/route.ts"]
    # the barrel is followed to the files that really define the names
    assert cart.imports["src/lib/price.ts"] > 0 and cart.imports["src/lib/tax.ts"] > 0
    assert route.imports["src/lib/price.ts"] > 0          # `.js` specifier finds the .ts file
    assert by["src/lib/price.test.ts"].imports["src/lib/price.ts"] > 0
    assert not any("node_modules" in p or p.startswith(("react", "next")) for f in fs for p in f.imports)   # npm: no edge


# ---------------------------------------------------------------- T1: renders and visible strings
def test_renders_resolved_through_barrels_and_namespaces(tmp_path):
    fs = make(tmp_path, {
        "src/components/Header.tsx": "export function Header() { return <h1>Hi</h1> }",
        "src/components/index.ts": "export { Header } from './Header'",
        "src/components/Layout.tsx": "export function Screen() { return null }",
        "src/screens/Home.tsx": (
            "import { View } from 'react-native'\n"
            "import { Header } from '../components'\n"
            "import * as Layout from '../components/Layout'\n"
            "function Row() { return <View/> }\n"
            "export function Home() {\n"
            "  return <View><Header/><Layout.Screen><Row/></Layout.Screen><div/></View>\n"
            "}\n"),
    })
    home = next(f for f in fs if f.path == "src/screens/Home.tsx")
    names = [n for n, _ in home.renders_raw]
    assert sorted(set(names)) == ["Header", "Layout", "Row", "View"]
    assert ("Header", 6) in home.renders_raw
    assert dict(home.renders) == {"src/components/Header.tsx": 1, "src/components/Layout.tsx": 1}
    assert next(f for f in fs if f.path == "src/components/Header.tsx").renders == {}


def test_strings_of_every_kind_with_lines(tmp_path):
    fs = make(tmp_path, {
        "src/A.tsx": (
            "import {msg, t} from '@lingui/core/macro'\n"                       # 1
            "export function A({n}) {\n"                                         # 2
            "  const a = msg`Save changes`\n"                                    # 3
            "  const b = t`Hello ${n}`\n"                                        # 4 skipped
            "  const c = t('Cancel')\n"                                          # 5
            "  const d = i18n._('Close')\n"                                      # 6
            "  return (\n"                                                       # 7
            "    <View testID=\"aRoot\" data-testid=\"a-root\">\n"               # 8
            "      <Input aria-label=\"Search box\" placeholder={'Type here'} alt='x'/>\n"  # 9
            "      <Text>\n"                                                     # 10
            "        Settings   and\n        more\n"                             # 11-12
            "      </Text>\n"
            "      <Trans>Account</Trans>\n"                                     # 14
            "    </View>)\n"
            "}\n"),
    })
    got = {(s, l, k) for s, l, k in fs[0].strings}
    assert ("Save changes", 3, "i18n") in got
    assert ("Cancel", 5, "i18n") in got and ("Close", 6, "i18n") in got
    assert not any("Hello" in s for s, _, _ in got)
    assert ("aRoot", 8, "test_id") in got and ("a-root", 8, "test_id") in got
    assert ("Search box", 9, "prop") in got and ("Type here", 9, "prop") in got and ("x", 9, "prop") in got
    assert ("Settings and more", 11, "jsx_text") in got
    assert ("Account", 14, "jsx_text") in got
    assert all(len(s) <= 120 and s for s, _, _ in got)


def test_long_and_empty_strings_dropped(tmp_path):
    fs = make(tmp_path, {"A.tsx": "export const A = () => <p title=''>" + "x" * 130 + "</p>\n"})
    assert fs[0].strings == []


def test_type_only_imports_make_no_edge(tmp_path):
    fs = make(tmp_path, {
        "a.ts": "export type A = 1", "b.ts": "export const B = 1; export type Bt = 1", "c.ts": "export const C = 1",
        "d.ts": "export type D = 1", "e.ts": "export type E = 1", "f.ts": "export const f = 1",
        "main.ts": "import type {A} from './a'\nimport {type B, C} from './b'\nimport {type D} from './d'\n"
                   "export type {E} from './e'\nimport './f'\nexport const x = [B, C]",
    })
    main = next(f for f in fs if f.path == "main.ts")
    assert set(main.imports) == {"b.ts", "f.ts"}
    assert main.reexports == []
    assert [n for _, names in main.raw_imports for _, n in names] == ["C"]


# ---------------------------------------------------------------- resolving platform variants
def test_resolve_falls_back_to_a_platform_variant():
    from appxray.scan_js import resolve
    assert resolve("./X", "src/a.ts", {"src/X.web.tsx"}, []) == "src/X.web.tsx"
    assert resolve("./X", "src/a.ts", {"src/X.tsx", "src/X.web.tsx"}, []) == "src/X.tsx"          # unsuffixed first
    assert resolve("./X", "src/a.ts", {"src/X.web.tsx", "src/X.native.tsx"}, []) == "src/X.native.tsx"   # sort order
    assert resolve("./d", "src/a.ts", {"src/d/index.web.tsx"}, []) == "src/d/index.web.tsx"
    assert resolve("./X", "src/a.ts", {"src/X.test.tsx"}, []) is None                              # not a platform suffix


# ---------------------------------------------------------------- text keys, and type re-exports
def _scan(tmp_path, src, name="x.tsx"):
    (tmp_path / name).write_text(src)
    from appxray.scan_js import scan_file
    return scan_file(tmp_path, tmp_path / name)


def test_i18n_keys_are_captured_as_literals_and_computed_keys_are_skipped(tmp_path):
    info = _scan(tmp_path, """
export const X = ({k, id}) => {
  const a = i18n.t('key.dot')
  const b = t('key.plain')
  const c = intl.formatMessage({id: 'key.intl'})
  const d = formatMessage({id: 'key.bare', defaultMessage: 'Hello'})
  const e = i18n.t(k)
  const f = t(`computed.${k}`)
  const g = formatMessage({id})
  return <><FormattedMessage id="key.fm"/><Trans i18nKey="key.trans"/><Trans i18nKey={k}/><FormattedMessage id={k}/></>
}""")
    keys = [(t, kind) for t, _, kind in info.strings if kind == "i18n"]
    assert sorted(t for t, _ in keys) == ["key.bare", "key.dot", "key.fm", "key.intl", "key.plain", "key.trans"]


def test_type_modifier_in_a_re_export_drops_only_that_name(tmp_path):
    info = _scan(tmp_path, "export {type A, B} from './x'", "barrel.ts")
    assert info.reexports == [("./x", "B", "B")]
