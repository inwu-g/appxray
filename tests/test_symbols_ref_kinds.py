"""References are plain, conditional or deferred; `reach(skip=...)` leaves the non-plain edges out."""
from test_symbols import make

LIBS = {f"src/{n}.ts": f"export const {n} = () => 1" for n in "abcdefghij"}


def seen_with(tmp_path, body, skip=frozenset(), imports="abcdefghij"):
    imp = "".join(f"import {{{n}}} from './{n}'\n" for n in imports)
    files = dict(LIBS, **{"src/S.tsx": imp + "export const S = (p) => {\n" + body + "\n}"})
    g, sym = make(tmp_path, files)
    seen = set()
    sym.reach(["src/S.tsx"], seen_out=seen, skip=skip)
    return {f"{n.split('/')[-1][:-3]}" for n, m in seen if m and n != "src/S.tsx"}


C, D, CD = frozenset({"conditional"}), frozenset({"deferred"}), frozenset({"conditional", "deferred"})


def test_default_skip_changes_nothing(tmp_path):
    body = "if (p) { a() }\n  return p && c()"
    assert seen_with(tmp_path / "x", body, frozenset(), imports="ac") == {"a", "c"}
    assert seen_with(tmp_path / "y", body, imports="ac") == {"a", "c"}


def test_if_ternary_logical_switch_and_catch_are_conditional(tmp_path):
    body = ("a()\n  if (p) { b() } else { c() }\n  const x = p ? d() : 1\n  p && e()\n  p || f()\n  p ?? g()\n"
            "  switch (p) { case 1: h(); break }\n  try { i() } catch (e2) { j() }\n  return null")
    assert seen_with(tmp_path / "a", body) == set("abcdefghij")
    assert seen_with(tmp_path / "b", body, C) == {"a", "i"}            # the condition and the try body stay plain


def test_the_condition_itself_and_the_left_operand_are_plain(tmp_path):
    body = "if (a()) { b() }\n  return b2() && c()"
    got = seen_with(tmp_path, body, C, imports="abc") | set()
    assert "a" in got and "b" not in got and "c" not in got


def test_event_handlers_effects_timers_and_promise_callbacks_are_deferred(tmp_path):
    body = ("a()\n  useEffect(() => { b() }, [])\n  setTimeout(() => c(), 1)\n  fetch('x').then(() => d())\n"
            "  return <button onClick={() => e()} onFocus={function () { f() }} label={g()}/>")
    assert seen_with(tmp_path / "a", body) >= set("abcdefg")
    assert seen_with(tmp_path / "b", body, D) == {"a", "g"}


def test_render_props_and_memo_callbacks_are_not_deferred(tmp_path):
    body = "const v = useMemo(() => a(), [])\n  return <List render={() => b()} onChange={p}/>"
    assert seen_with(tmp_path, body, D, imports="ab") == {"a", "b"}


def test_a_name_used_plainly_and_conditionally_is_plain(tmp_path):
    body = "a()\n  if (p) { a() }\n  return null"
    assert seen_with(tmp_path, body, C, imports="a") == {"a"}


def test_nested_kinds_count_as_both(tmp_path):
    body = ("a()\n  if (p) { setTimeout(() => b(), 1) }\n  useEffect(() => { if (p) c() }, [])\n"
            "  if (p) { d() }\n  useEffect(() => { e() }, [])\n  return null")
    imp = "abcde"
    assert seen_with(tmp_path / "a", body, C, imports=imp) == {"a", "e"}        # b, c, d are in a condition
    assert seen_with(tmp_path / "b", body, D, imports=imp) == {"a", "d"}        # b, c, e are in a callback
    assert seen_with(tmp_path / "c", body, CD, imports=imp) == {"a"}


def test_a_name_with_one_conditional_and_one_deferred_use_goes_with_both_skips(tmp_path):
    body = "if (p) { a() }\n  return <b onClick={() => a()}/>"
    assert seen_with(tmp_path / "a", body, C, imports="a") == {"a"}                  # the deferred use is not conditional
    assert seen_with(tmp_path / "b", body, CD, imports="a") == set()


def test_method_calls_follow_the_same_rule(tmp_path):
    files = {"src/k.ts": "export class K { go() { return 1 }\n other() { return 2 } }\nexport const k = new K()",
             "src/S.tsx": "import {k} from './k'\nexport const S = (p) => { k.go(); if (p) { k.other() } }"}
    g, sym = make(tmp_path, files)
    seen = set(); sym.reach(["src/S.tsx"], seen_out=seen, skip=C)
    names = {m for n, m in seen if m}
    assert "K.go" in names and "K.other" not in names
