"""Symbol-level reachability: a walk follows imported *names*, not whole files.

A symbol is a top-level declaration (function, class, enum, `const`/`let`/`var` binding, `export default <expression>`).
It uses the declarations of its own file and the imported names its body mentions. An import reaches only the
declaration behind the name, through renames, default exports and barrels (a barrel passed through counts as reached).
A namespace import (`import * as L`) follows the members used (`L.m`), or all exports when `L` is passed as a value.
`import()` and `require` follow all exports. Top-level statements that are not declarations run when their file is
reached; a bare import (`import './x'`) reaches that file, so only its top-level statements run.

Types never make an edge: type positions (`type_identifier`, annotations, `import type`) are not read.

React context: reaching a `createContext` declaration also reaches what each declaration that renders its provider
(`<X.Provider value>` or `<X value>`) mentions, except JSX element names (what the provider renders) and that
declaration's own name. Provider state and logic count; the dialog it renders does not.

Platform variants of a node share one name table: a name resolves across all of them.

Precision rules (without each, one Grafana screen reached every symbol):
- Context: reading a context reaches what the provider's `value=` expression uses, and the locals of the provider
  declaration that expression is built from; not the rest of the provider component (its routes, its children).
- Class methods: a method (or a function-valued field) is its own unit `Class.method`. The class unit is the constructor,
  the other fields, decorators and the `extends` clause. A property access `R.m` (also `R?.m`, `R['m']`) goes to a method
  by its receiver R:
  * `this.m` / `super.m`: the method of the unit's own class, or of a base class (`extends`).
  * R a name, a call `R(...)`, `new R(...)`, or a local initialised from one of these: R is resolved to a declaration and
    from there to classes, through `new C`, type annotations (`let s: C`, `(): C`), what a function returns, and
    interfaces (a class that `implements` the interface name). A receiver that resolves to anything else (a plain object,
    a function, a global such as `JSON`) reaches no method.
  * An unknown receiver (a parameter, a local without such an initialiser, `const {m} = x`): the name matches the
    method of every class or registry that defines it, once that owner is reached. Before, only a unique owner
    whose name no object literal or interface member used; now a non-unique match is kept and its step is conditional,
    `receiver unknown: .m (one of N owners)` / `(also a plain object key)`.
  React lifecycle methods (`render`, `componentDidMount`, ...) are reached with their class. Types still make no edge;
  they are read only to pick the class of a receiver. Calls through an interface do not reach subclasses that override.
- Registries: a top-level object literal with at least REGISTRY_MIN entries whose values are names or functions is a
  lookup table. Its entries are units `Table.key`, reached like methods (by an accessed property name or literal key);
  Keep and tag: `Object.values(T)` / `Object.entries(T)` / `...T` reach every entry (plain steps); `T[expr]` with a
  computed key reaches every entry, each step conditional with the text `T[expr] picks '<key>' (one of N)`.

Known limits (over- and under-approximations, stated so they can be checked): scope is approximated by dropping every
name that is bound anywhere inside a declaration (parameters, local `const`s) from that declaration's uses, so a local
that shadows an import hides it, and a name that is both bound and used globally in one declaration is lost; calls
through event emitters, dependency injection and string keys are not seen; the side effects of modules that are
never imported are not seen."""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

from .adapters import _TEST_PATH
from .scan_js import _parser, _str, aliases_for, resolve

_SKIP = {"type_annotation", "type_arguments", "type_parameters", "type_query", "nested_type_identifier", "type_predicate",
         "type_alias_declaration", "interface_declaration", "implements_clause", "generic_type", "index_type_query",
         "ambient_declaration", "import_alias", "extends_type_clause", "opting_type_annotation"}
_DECLS = {"function_declaration", "generator_function_declaration", "class_declaration", "abstract_class_declaration",
          "enum_declaration"}
_PATTERN_WRAP = {"required_parameter", "optional_parameter"}
REGISTRY_MIN = 8
# members of JavaScript's built-in objects (Array, String, Promise, Map, Set, Object, Function). An unknown
# receiver calling one of these is almost always the built-in, so the name is never matched to a class method by name.
BUILTIN_NAMES = frozenset("""map filter reduce reduceRight forEach find findIndex findLast findLastIndex some every includes
indexOf lastIndexOf push pop shift unshift slice splice concat join sort reverse flat flatMap fill at keys values entries
length toString toLocaleString valueOf toLowerCase toUpperCase trim trimStart trimEnd split replace replaceAll startsWith
endsWith match matchAll substring substr padStart padEnd charAt charCodeAt codePointAt localeCompare normalize repeat
search then catch finally has delete clear add apply call bind hasOwnProperty toFixed toISOString getTime""".split())
ALL_ENTRIES = "*"       # receiver "method" names: every entry of a registry (Object.values(T), ...T)
ANY_ENTRY = "*?"        # one entry picked by a computed key (T[expr]): every entry, each step conditional
LIFECYCLE = {"render", "componentDidMount", "componentDidUpdate", "componentWillUnmount", "shouldComponentUpdate",
             "getSnapshotBeforeUpdate", "componentDidCatch", "getDerivedStateFromProps", "getDerivedStateFromError",
             "UNSAFE_componentWillMount", "UNSAFE_componentWillReceiveProps", "UNSAFE_componentWillUpdate",
             "getChildContext", "toString", "toJSON", "valueOf"}
_FN_VALUES = {"arrow_function", "function_expression", "function", "generator_function"}
_DEFERRED_CALLEES = {"useEffect", "useLayoutEffect", "useCallback", "setTimeout", "setInterval", "requestAnimationFrame",
                     "then", "catch", "finally", "addEventListener", "subscribe"}
_LOGICAL = {b"&&", b"||", b"??"}


@dataclass
class Decl:
    names: list                                             # every name this declaration binds (a destructuring binds several)
    refs: set = field(default_factory=set)                  # identifiers used, not as a JSX element name
    jsx: set = field(default_factory=set)                   # root names of rendered JSX elements
    providers: set = field(default_factory=set)             # X in <X.Provider value> / <X value>
    members: dict = field(default_factory=dict)             # namespace local -> member names used (`L.m`)
    dyn: set = field(default_factory=set)                   # specs of import() / require()
    bare: set = field(default_factory=set)                  # specs of `import './x'`
    is_context: bool = False
    file: "FileSyms | None" = None
    props: set = field(default_factory=set)                 # property names accessed: x.m, x?.m, x['m'], const {m} = x
    provider_refs: set = field(default_factory=set)         # what the `value=` of the providers it renders uses
    subs: dict = field(default_factory=dict)                # class / registry: property name -> unit name ("C.m")
    always: set = field(default_factory=set)                # sub units reached with their owner (React lifecycle)
    owner: str | None = None                                # a sub unit: the class or registry name
    recv: set = field(default_factory=set)                  # (receiver root name, property) for R.m / R().m / new R().m
    this_props: set = field(default_factory=set)            # this.m / super.m
    value_roots: set = field(default_factory=set)           # names this declaration's value comes from (new C, types, returns)
    bases: list = field(default_factory=list)               # a class: names in its `extends` clause
    implements: list = field(default_factory=list)          # a class: interface names it implements
    is_class: bool = False
    ref_flags: dict = field(default_factory=dict)           # reference key -> {(conditional, deferred)} of each place it is used
    called: set = field(default_factory=set)                # property names called as `x.m(...)` / `x?.m(...)`
    field_types: dict = field(default_factory=dict)         # a class: field name -> names its value's type comes from
    paths: dict = field(default_factory=dict)               # root name -> member paths used (`L.a.b` -> ("a", "b"), JSX too)
    bare_names: set = field(default_factory=set)            # names used other than as the root of a member path

    def skipped(self, key, skip) -> bool:
        """True when every place `key` is used is of a kind in `skip` ("conditional" / "deferred"). A key never recorded is plain."""
        if not skip:
            return False
        fl = self.ref_flags.get(key)
        return bool(fl) and all(("conditional" in skip and c) or ("deferred" in skip and d) for c, d in fl)

@dataclass
class FileSyms:
    path: str
    node: str
    decls: dict = field(default_factory=dict)               # name -> Decl
    top: Decl = field(default_factory=lambda: Decl(["<top>"]))   # the statements that are not declarations
    imports: dict = field(default_factory=dict)             # local name -> (spec, imported name | "default" | "*")
    exports: dict = field(default_factory=dict)             # exported name -> local name
    reexports: list = field(default_factory=list)           # (spec, original name | "*", exported-as | "*")
    all_decls: list = field(default_factory=list)
    type_imports: dict = field(default_factory=dict)        # `import type` / `{type X}`: read only to pick a receiver's class
    member_names: set = field(default_factory=set)          # object literal keys and interface members defined here
    callback_props: set = field(default_factory=set)        # interface / type members with a function type (`onX?: () => void`)


# ---------------------------------------------------------------- reading one file
def _pattern_names(n) -> set:
    """Names bound by a parameter / declarator pattern (default-value expressions are not binders)."""
    if n is None:
        return set()
    t = n.type
    if t in ("identifier", "shorthand_property_identifier_pattern"):
        return {n.text.decode()}
    if t in _PATTERN_WRAP:
        return _pattern_names(n.child_by_field_name("pattern"))
    if t in ("assignment_pattern", "object_assignment_pattern"):
        return _pattern_names(n.child_by_field_name("left"))
    if t == "pair_pattern":
        return _pattern_names(n.child_by_field_name("value"))
    if t in ("object_pattern", "array_pattern", "rest_pattern", "formal_parameters"):
        out = set()
        for c in n.children:
            out |= _pattern_names(c)
        return out
    return set()


def _ctor_field_types(ctor, out: dict) -> None:
    """Field types a constructor declares: parameter properties (`constructor(private srv: Srv)`) and `this.f = <expr>`
    assignments (the type of a parameter it is assigned from, or the root of `new X()` / `X()` / `X`)."""
    params = ctor.child_by_field_name("parameters")
    ptypes = {}
    for p in (params.named_children if params is not None else []):
        if p.type not in ("required_parameter", "optional_parameter"):
            continue
        pat = p.child_by_field_name("pattern")
        ta = p.child_by_field_name("type") or next((x for x in p.children if x.type == "type_annotation"), None)
        if pat is None or pat.type != "identifier":
            continue
        names = _type_names(ta)
        ptypes[pat.text.decode()] = names
        if any(x.type == "accessibility_modifier" or x.type == "readonly" for x in p.children) and names:
            out.setdefault(pat.text.decode(), set()).update(names)
    body = ctor.child_by_field_name("body")
    stack = [body] if body is not None else []
    while stack:
        x = stack.pop()
        if x.type == "assignment_expression":
            left, right = x.child_by_field_name("left"), x.child_by_field_name("right")
            if left is not None and left.type == "member_expression":
                o, f = left.child_by_field_name("object"), left.child_by_field_name("property")
                if o is not None and o.type == "this" and f is not None:
                    r = _receiver_root(right)
                    got = set(ptypes.get(r, ())) if r in ptypes else ({r} if r and not r.startswith("this") else set())
                    if got:
                        out.setdefault(f.text.decode(), set()).update(got)
        if x.type not in _FN_VALUES:
            stack.extend(x.children)


def _pattern_nodes(n) -> set:
    """Ids of the destructuring pattern nodes in a parameter list (not inside default values)."""
    out, stack = set(), [n]
    while stack:
        x = stack.pop()
        if x.type in ("shorthand_property_identifier_pattern", "pair_pattern"):
            out.add(x.id)
        if x.type in ("formal_parameters", "required_parameter", "optional_parameter", "object_pattern", "array_pattern",
                      "pair_pattern", "rest_pattern", "assignment_pattern", "object_assignment_pattern"):
            stack.extend(c for c in x.children if c.type not in _FN_VALUES)
    return out


def _unwrap(n):
    while n is not None and n.type in ("as_expression", "satisfies_expression", "parenthesized_expression",
                                       "non_null_expression", "type_assertion"):
        n = n.named_children[0] if n.named_children else None
    return n


_COND_MAX = 60


def _shorten(s: str) -> str:
    """`s` cut to _COND_MAX characters, the last one `…` when cut."""
    return s if len(s) <= _COND_MAX else s[:_COND_MAX - 1] + "…"


def _flat(n) -> str:
    """The source text of `n` on one line, whitespace collapsed."""
    return " ".join(n.text.decode(errors="replace").split()) if n is not None else ""


def _cond_text(n, negate: bool = False) -> str:
    """The text of a condition (outer parentheses dropped), `!x` / `!(x)` when negated; never empty."""
    while n is not None and n.type == "parenthesized_expression" and n.named_children:
        n = n.named_children[0]
    s = _flat(n) or "condition"
    if negate:
        simple = n is not None and n.type in ("identifier", "member_expression", "call_expression", "this")
        if n is not None and n.type == "unary_expression" and s.startswith("!"):
            s = s[1:].strip()
        else:
            s = f"!{s}" if simple else f"!({s})"
    return _shorten(s)


def _is_create_context(value) -> bool:
    v = _unwrap(value)
    if v is None or v.type != "call_expression":
        return False
    fn = v.child_by_field_name("function")
    if fn is None:
        return False
    if fn.type == "identifier":
        return fn.text == b"createContext"
    if fn.type == "member_expression":
        p = fn.child_by_field_name("property")
        return p is not None and p.text == b"createContext"
    return False


_RECV_WRAP = {"parenthesized_expression", "await_expression", "non_null_expression", "as_expression",
              "satisfies_expression", "type_assertion"}


def _receiver_root(n):
    """'this' for this/super, the name R for `R`, `R(...)`, `new R(...)`; None for anything else."""
    while n is not None and n.type in _RECV_WRAP:
        n = n.named_children[0] if n.named_children else None
    if n is None:
        return None
    if n.type in ("this", "super"):
        return "this"
    if n.type == "member_expression":                       # this.field -> "this.field", resolved by the field's type
        o, p = n.child_by_field_name("object"), n.child_by_field_name("property")
        if o is not None and o.type == "this" and p is not None and p.type in ("property_identifier", "private_property_identifier"):
            return "this." + p.text.decode()
        return None
    if n.type == "identifier":
        return n.text.decode()
    if n.type == "call_expression":
        fn = n.child_by_field_name("function")
        if fn is not None and fn.type == "member_expression":     # `X.create(...)`, a static factory on X
            o, p = fn.child_by_field_name("object"), fn.child_by_field_name("property")
            if o is not None and o.type == "identifier" and p is not None and p.type == "property_identifier":
                return f"{o.text.decode()}.{p.text.decode()}"
            return None
        return fn.text.decode() if fn is not None and fn.type == "identifier" else None
    if n.type == "new_expression":
        c = n.child_by_field_name("constructor")
        return c.text.decode() if c is not None and c.type == "identifier" else None
    return None


def _type_names(n) -> set:
    """Type names an annotation mentions (`Promise<Foo | Bar>` gives Promise, Foo, Bar; `ns.T` gives T)."""
    out, stack = set(), [n] if n is not None else []
    while stack:
        x = stack.pop()
        if x.type == "type_identifier":
            out.add(x.text.decode())
        elif x.type == "nested_type_identifier":
            if x.named_children:
                out.add(x.named_children[-1].text.decode())
            continue
        stack.extend(x.children)
    return out


def _value_roots(fn_or_value) -> set:
    """What a declaration's value comes from: for a function, its return type and the roots of what it returns;
    otherwise the receiver root of the expression."""
    v = _unwrap(fn_or_value)
    if v is None:
        return set()
    if v.type not in _FN_VALUES and v.type not in ("function_declaration", "generator_function_declaration",
                                                   "method_definition"):
        r = _receiver_root(v)
        return {r} if r and r != "this" else set()
    out = _type_names(v.child_by_field_name("return_type"))
    body = v.child_by_field_name("body")
    if body is None:
        return out
    if body.type != "statement_block":
        r = _receiver_root(body)
        return out | ({r} if r and r != "this" else set())
    stack, locals_, returned = list(body.children), {}, []
    while stack:
        x = stack.pop()
        if x.type in _FN_VALUES or x.type in ("function_declaration", "class_declaration", "class"):
            continue
        if x.type == "variable_declarator":             # `const l = new C(); ...; return l`
            nm, val = x.child_by_field_name("name"), x.child_by_field_name("value")
            if nm is not None and nm.type == "identifier" and val is not None:
                r = _receiver_root(val)
                if r and r != "this":
                    locals_[nm.text.decode()] = r
        if x.type == "return_statement" and x.named_children:
            r = _receiver_root(x.named_children[0])
            if r and r != "this":
                returned.append(r)
            continue
        stack.extend(x.children)
    for r in returned:
        hops = 0
        while r in locals_ and hops < 4:
            r, hops = locals_[r], hops + 1
        out.add(r)
    return out


def _collect(node, ns_locals: set, into: Decl) -> None:
    """Fill `into` with what the subtree uses; names bound inside it (parameters, local declarations) are removed."""
    bound: set = set()
    recv: list = []
    local_roots: dict = {}
    stack = [(node, False, False)]                      # (node, inside a condition, inside a deferred callback)
    param_pats: set = set()                             # ids of destructuring patterns in parameter lists
    fl = [False, False]
    member_obj: set = set()                             # ids of identifiers that are the root of a member path

    def path_up(n, first):
        """The member path from member_expression `n` (whose property is `first`) up through enclosing `.x` accesses."""
        out, cur = [first], n
        while cur.parent is not None and cur.parent.type == "member_expression":
            o = cur.parent.child_by_field_name("object")
            p = cur.parent.child_by_field_name("property")
            if o is None or o.id != cur.id or p is None or p.type != "property_identifier":
                break
            out.append(p.text.decode())
            cur = cur.parent
        return tuple(out)

    def rec(key):
        into.ref_flags.setdefault(key, set()).add((fl[0], fl[1]))

    def access(obj, m, line=None):
        r = _receiver_root(obj)
        if r == "this":
            into.this_props.add(m); rec(("this", m))
        elif r:
            recv.append((r, m, fl[0], fl[1], line))
        else:
            into.props.add(m); rec(("prop", m))

    def push_kids(n, c, d):
        """Children of `n` onto the stack with the condition / deferred flags they inherit. The condition flag is False or
        the text of the innermost condition."""
        t = n.type
        if t in ("if_statement", "ternary_expression"):
            cn = n.child_by_field_name("condition")
            yes, no = n.child_by_field_name("consequence"), n.child_by_field_name("alternative")
            by = {}
            if yes is not None:
                by[yes.id] = _cond_text(cn)
            if no is not None:
                by[no.id] = _cond_text(cn, negate=True)
            stack.extend((x, by.get(x.id, c), d) for x in n.children)
        elif t == "binary_expression":
            op, left, right = (n.child_by_field_name(k) for k in ("operator", "left", "right"))
            cond = op is not None and op.text in _LOGICAL and right is not None
            txt = None
            if cond:
                txt = (_cond_text(left) if op.text == b"&&" else _cond_text(left, negate=True) if op.text == b"||"
                       else _shorten(f"{_cond_text(left)} == null"))
            stack.extend((x, txt if cond and x.id == right.id else c, d) for x in n.children)
        elif t in ("switch_case", "switch_default"):
            val = n.child_by_field_name("value")
            txt = "default" if val is None else _shorten("case " + _flat(val))
            stack.extend((x, c if val is not None and x.id == val.id else txt, d) for x in n.children)
        elif t == "catch_clause":
            stack.extend((x, "catch", d) for x in n.children)
        elif t == "call_expression":
            fn, args = n.child_by_field_name("function"), n.child_by_field_name("arguments")
            name = None
            if fn is not None and fn.type == "identifier":
                name = fn.text.decode()
            elif fn is not None and fn.type == "member_expression" and fn.child_by_field_name("property") is not None:
                name = fn.child_by_field_name("property").text.decode()
            for x in n.children:
                if args is not None and x.id == args.id and name in _DEFERRED_CALLEES:
                    stack.extend((y, c, d or y.type in _FN_VALUES) for y in x.children)      # the callbacks are deferred
                else:
                    stack.append((x, c, d))
        elif t == "jsx_attribute":
            nm = n.children[0].text.decode() if n.children else ""
            handler = len(nm) > 2 and nm.startswith("on") and nm[2].isupper()
            stack.extend((x, c, d or (handler and x.type == "jsx_expression")) for x in n.children)
        else:
            stack.extend((x, c, d) for x in n.children)
    while stack:
        n, c0, d0 = stack.pop()
        fl[0], fl[1] = c0, d0
        t = n.type
        if t in _SKIP:
            continue
        if t == "identifier" or t == "shorthand_property_identifier":
            nm_ = n.text.decode()
            into.refs.add(nm_); rec(nm_)
            if n.id not in member_obj:
                into.bare_names.add(nm_)
            continue
        if t in ("jsx_opening_element", "jsx_self_closing_element"):
            attrs = [c for c in n.children if c.type == "jsx_attribute"]
            has_value = any(a.children and a.children[0].text == b"value" for a in attrs)
            nm = n.child_by_field_name("name")
            if nm is not None and nm.type == "identifier" and nm.text[:1].isupper():
                into.jsx.add(nm.text.decode()); rec(nm.text.decode())
                into.bare_names.add(nm.text.decode())
                if has_value:
                    into.providers.add(nm.text.decode())
            elif nm is not None and nm.type == "member_expression":
                parts = []
                cur = nm
                while cur is not None and cur.type == "member_expression":
                    p = cur.child_by_field_name("property")
                    parts.append(p.text.decode() if p is not None else "")
                    cur = cur.child_by_field_name("object")
                parts.reverse()
                if cur is not None and cur.type == "identifier":
                    root = cur.text.decode()
                    into.paths.setdefault(root, set()).add(tuple(parts))
                    if root in ns_locals:
                        into.members.setdefault(root, set()).add(parts[0]); rec(("ns", root, parts[0]))
                    else:
                        into.jsx.add(root); rec(root)
                        if has_value and parts == ["Provider"]:
                            into.providers.add(root)
            for x in attrs:
                stack.append((x, c0, d0))
            continue
        if t == "member_expression":
            obj, prop = n.child_by_field_name("object"), n.child_by_field_name("property")
            if obj is not None and obj.type == "identifier" and prop is not None and prop.type == "property_identifier":
                member_obj.add(obj.id)
                into.paths.setdefault(obj.text.decode(), set()).add(path_up(n, prop.text.decode()))
            if obj is not None and obj.type == "identifier" and obj.text.decode() in ns_locals and prop is not None:
                into.members.setdefault(obj.text.decode(), set()).add(prop.text.decode()); rec(("ns", obj.text.decode(), prop.text.decode()))
                continue
            if prop is not None and prop.type in ("property_identifier", "private_property_identifier"):
                access(obj, prop.text.decode(), prop.start_point[0] + 1)
        elif t == "subscript_expression":
            ix, obj = n.child_by_field_name("index"), n.child_by_field_name("object")
            if ix is not None and ix.type == "string":
                access(obj, _str(ix) or "", ix.start_point[0] + 1)
            elif ix is not None and ix.type != "number":         # a computed key picks one entry of a registry
                r = _receiver_root(obj)
                if r and r != "this":
                    recv.append((r, ANY_ENTRY, f"{_flat(obj)}[{_flat(ix)}]", fl[1], None))
        elif t == "spread_element":
            x = n.named_children[0] if n.named_children else None
            if x is not None and x.type == "identifier":
                recv.append((x.text.decode(), ALL_ENTRIES, fl[0], fl[1], None))
        elif t == "shorthand_property_identifier_pattern" and n.id not in param_pats:
            into.props.add(n.text.decode()); rec(("prop", n.text.decode()))
        elif t == "pair_pattern" and n.id not in param_pats:
            k = n.child_by_field_name("key")
            if k is not None and k.type in ("property_identifier", "string"):
                pk = k.text.decode() if k.type == "property_identifier" else (_str(k) or "")
                into.props.add(pk); rec(("prop", pk))
        if t == "call_expression":
            fn = n.child_by_field_name("function")
            args = n.child_by_field_name("arguments")
            if fn is not None and fn.type == "member_expression" and fn.child_by_field_name("property") is not None:
                into.called.add(fn.child_by_field_name("property").text.decode())
            if fn is not None and fn.type == "member_expression" and args is not None and args.named_children:
                o, p = fn.child_by_field_name("object"), fn.child_by_field_name("property")
                if o is not None and o.text == b"Object" and p is not None and p.text in (b"values", b"entries"):
                    r = _receiver_root(args.named_children[0])          # the whole registry is used
                    if r and r != "this":
                        recv.append((r, ALL_ENTRIES, fl[0], fl[1], None))
            first = next((c for c in args.children if c.type == "string"), None) if args is not None else None
            if fn is not None and first is not None and (fn.type == "import" or (fn.type == "identifier" and fn.text == b"require")):
                into.dyn.add(_str(first) or ""); rec(("dyn", _str(first) or ""))
        if t == "variable_declarator":
            bound |= _pattern_names(n.child_by_field_name("name"))
            nm_, val_ = n.child_by_field_name("name"), n.child_by_field_name("value")
            if nm_ is not None and nm_.type == "identifier" and val_ is not None:
                r = _receiver_root(val_)
                if r and r != "this":
                    local_roots[nm_.text.decode()] = r
        elif t == "formal_parameters":
            bound |= _pattern_names(n)
            param_pats.update(_pattern_nodes(n))          # `({onDelete}) =>` names a prop the caller passes, not a method
        elif t == "arrow_function":
            p = n.child_by_field_name("parameter")
            if p is not None:
                bound |= _pattern_names(p)
        elif t == "catch_clause":
            bound |= _pattern_names(n.child_by_field_name("parameter"))
        elif t in ("function_expression", "function", "class", "function_declaration", "generator_function_declaration",
                   "class_declaration"):
            nm = n.child_by_field_name("name")
            if nm is not None:
                bound.add(nm.text.decode())
        elif t in ("as_expression", "satisfies_expression"):
            if n.named_children:
                stack.append((n.named_children[0], c0, d0))           # the type part is not read
            continue
        push_kids(n, c0, d0)
    into.refs -= bound
    into.jsx -= bound
    into.providers -= bound
    into.bare_names -= bound
    for b in bound:
        into.paths.pop(b, None)
    for r, m, rc, rd, line in recv:
        hops = 0
        while r in bound and r in local_roots and hops < 4:
            r, hops = local_roots[r], hops + 1
        fl[0], fl[1] = rc, rd
        if "." in r and r.split(".", 1)[0] in bound:
            r = r.split(".", 1)[0]                          # `svc.create().m` on a local or parameter: unknown receiver
        if r in bound and m in (ALL_ENTRIES, ANY_ENTRY):
            continue                                        # a whole / computed use of an object we cannot follow
        if r in bound:
            into.props.add(m); rec(("prop", m))             # a parameter or a local we cannot follow: unknown receiver
        else:
            into.recv.add((r, m)); rec(("recv", r, m))
    into.dyn.discard("")
    into.props.discard("")
    return bound


def _provider_refs(node, ns_locals: set) -> set:
    """Names the `value=` of every context provider rendered under `node` uses, after replacing each local of `node`
    by what its initializer uses (so `const api = useMemo(() => makeApi())` + `value={{api}}` gives makeApi)."""
    locals_: dict = {}
    values: list = []
    stack = [node]
    while stack:
        n = stack.pop()
        if n.type in _SKIP:
            continue
        if n.type == "variable_declarator" and n.child_by_field_name("value") is not None:
            for nm in _pattern_names(n.child_by_field_name("name")):
                locals_[nm] = n.child_by_field_name("value")
        if n.type in ("jsx_opening_element", "jsx_self_closing_element"):
            for a in n.children:
                if a.type == "jsx_attribute" and a.children and a.children[0].text == b"value" and len(a.children) > 1:
                    values.append(a.children[-1])
        stack.extend(n.children)
    whole = Decl([])
    bound = _collect(node, ns_locals, whole)
    out, todo, done = set(), [], set()
    for v in values:
        d = Decl([]); _collect(v, ns_locals, d); todo += list(d.refs)
    while todo:
        nm = todo.pop()
        if nm in done:
            continue
        done.add(nm)
        if nm in locals_:
            d = Decl([]); _collect(locals_[nm], ns_locals, d); todo += list(d.refs)
        else:
            out.add(nm)
    return out - bound


def _registry_entries(value):
    """[(key, value node)] when `value` is an object literal of at least REGISTRY_MIN entries whose values are names or
    functions, with plain keys; None otherwise."""
    v = _unwrap(value)
    if v is None or v.type != "object":
        return None
    out = []
    for c in v.named_children:
        if c.type == "shorthand_property_identifier":
            out.append((c.text.decode(), c))
        elif c.type == "pair":
            k, val = c.child_by_field_name("key"), _unwrap(c.child_by_field_name("value"))
            if k is None or val is None or k.type not in ("property_identifier", "string", "number"):
                return None
            if val.type != "identifier" and val.type not in _FN_VALUES:
                return None
            out.append((_str(k) if k.type == "string" else k.text.decode(), val))
        elif c.type == "comment":
            continue
        else:
            return None                                         # spread, method, computed key: an ordinary object
    return out if len(out) >= REGISTRY_MIN else None


def parse_file(root: Path, path: str, node: str) -> FileSyms:
    src = (root / path).read_bytes()
    tree = _parser(root / path).parse(src).root_node
    fs = FileSyms(path, node)
    fs.top.file = fs
    imports_ns: set = set()

    for c in tree.children:                                    # type imports: only to pick the class of a receiver
        if c.type == "import_statement":
            spec = _str(c.child_by_field_name("source"))
            all_type = any(x.type == "type" for x in c.children)
            clause = next((x for x in c.children if x.type == "import_clause"), None)
            for d in (clause.children if clause is not None else []):
                if d.type == "named_imports":
                    for sp in d.children:
                        if sp.type == "import_specifier" and (all_type or any(x.type == "type" for x in sp.children)):
                            nm, al = sp.child_by_field_name("name"), sp.child_by_field_name("alias")
                            fs.type_imports[(al or nm).text.decode()] = (spec, nm.text.decode())
                elif d.type == "identifier" and all_type:
                    fs.type_imports[d.text.decode()] = (spec, "default")
    stack = [tree]                                             # names an object literal or interface defines
    while stack:
        x = stack.pop()
        k = None
        if x.type == "pair" or (x.type == "method_definition" and x.parent is not None and x.parent.type == "object") or \
                x.type in ("property_signature", "method_signature"):
            k = x.child_by_field_name("key") or x.child_by_field_name("name")
        elif x.type == "shorthand_property_identifier":
            fs.member_names.add(x.text.decode())
        if k is not None:
            fs.member_names.add(_str(k) if k.type == "string" else k.text.decode())
            if x.type == "property_signature":
                ta = next((c for c in x.children if c.type == "type_annotation"), None)
                if ta is not None and any(c.type == "function_type" for c in ta.named_children):
                    fs.callback_props.add(_str(k) if k.type == "string" else k.text.decode())
        stack.extend(x.children)
    fs.member_names.discard(None)

    for c in tree.children:                                    # imports first: namespace locals are needed to read bodies
        if c.type == "import_statement" and not any(x.type == "type" for x in c.children):
            spec = _str(c.child_by_field_name("source"))
            clause = next((x for x in c.children if x.type == "import_clause"), None)
            if clause is None:
                fs.top.bare.add(spec or "")
                continue
            for d in clause.children:
                if d.type == "identifier":
                    fs.imports[d.text.decode()] = (spec, "default")
                elif d.type == "namespace_import":
                    for x in d.children:
                        if x.type == "identifier":
                            fs.imports[x.text.decode()] = (spec, "*"); imports_ns.add(x.text.decode())
                elif d.type == "named_imports":
                    for s in d.children:
                        if s.type == "import_specifier" and not any(x.type == "type" for x in s.children):
                            nm, al = s.child_by_field_name("name"), s.child_by_field_name("alias")
                            fs.imports[(al or nm).text.decode()] = (spec, nm.text.decode())

    def add_decl(names, node_, value=None, exported=None):
        d = Decl(list(names), file=fs)
        _collect(node_, imports_ns, d)
        d.is_context = value is not None and _is_create_context(value)
        d.refs -= set(names)
        d.jsx -= set(names)
        if d.providers:
            d.provider_refs = _provider_refs(node_, imports_ns) - set(names)
        for nm in names:
            fs.decls[nm] = d
        fs.all_decls.append(d)
        return d

    def add_sub(owner: Decl, prop: str, nodes):
        unit = f"{owner.names[0]}.{prop}"
        d = Decl([unit], file=fs, owner=owner.names[0])
        for x in nodes:
            _collect(x, imports_ns, d)
        d.refs.discard(unit)
        if d.providers:
            d.provider_refs = set().union(*(_provider_refs(x, imports_ns) for x in nodes))
        for x in nodes:                                      # what the method returns (a static factory)
            d.value_roots |= _value_roots(x if x.type == "method_definition" else x.child_by_field_name("value"))
        fs.decls[unit] = d
        fs.all_decls.append(d)
        owner.subs[prop] = unit

    def add_class(name: str, n):
        """The class unit (constructor, fields, decorators, extends) and one unit per method / function-valued field."""
        d = Decl([name], file=fs, is_class=True)
        fs.decls[name] = d
        fs.all_decls.append(d)
        for h in n.children:
            if h.type == "class_heritage":
                for cl in h.children:
                    if cl.type == "extends_clause":
                        v = cl.child_by_field_name("value")
                        if v is not None and v.type == "identifier":
                            d.bases.append(v.text.decode())
                    elif cl.type == "implements_clause":
                        d.implements += sorted(_type_names(cl))
        methods = []
        for c in n.children:
            if c.type == "class_body":
                for m in c.named_children:
                    mn = m.child_by_field_name("name") or m.child_by_field_name("property")
                    plain = mn is not None and mn.type in ("property_identifier", "private_property_identifier")
                    if m.type in ("public_field_definition", "field_definition") and plain:      # field types
                        ta = m.child_by_field_name("type") or next((x for x in m.children if x.type == "type_annotation"), None)
                        got = _type_names(ta) | _value_roots(m.child_by_field_name("value"))
                        if got:
                            d.field_types.setdefault(mn.text.decode(), set()).update(got)
                    if m.type == "method_definition" and mn is not None and mn.text == b"constructor":
                        _ctor_field_types(m, d.field_types)
                    if m.type == "method_definition" and plain and mn.text != b"constructor":
                        methods.append((mn.text.decode(), m))
                    elif m.type in ("public_field_definition", "field_definition") and plain and \
                            _unwrap(m.child_by_field_name("value")) is not None and \
                            _unwrap(m.child_by_field_name("value")).type in _FN_VALUES:
                        methods.append((mn.text.decode(), m))
                    else:
                        _collect(m, imports_ns, d)
            elif c.type not in ("type_identifier", "identifier", "type_parameters"):
                _collect(c, imports_ns, d)                      # extends clause, decorators
        d.refs.discard(name); d.jsx.discard(name)
        if d.providers:
            d.provider_refs = _provider_refs(n, imports_ns) - {name}
        for prop, m in methods:
            add_sub(d, prop, [m])
            if prop in LIFECYCLE:
                d.always.add(prop)
        return d

    def declaration(n, exported: bool, default: bool = False):
        t = n.type
        if t in _DECLS:
            nm = n.child_by_field_name("name")
            if nm is None:
                return
            name = nm.text.decode()
            if t in ("class_declaration", "abstract_class_declaration"):
                add_class(name, n)
            else:
                add_decl([name], n).value_roots = _value_roots(n)
            if exported:
                fs.exports["default" if default else name] = name
        elif t in ("lexical_declaration", "variable_declaration"):
            for d in n.children:
                if d.type != "variable_declarator":
                    continue
                names = sorted(_pattern_names(d.child_by_field_name("name")))
                entries = _registry_entries(d.child_by_field_name("value")) if len(names) == 1 else None
                if entries:
                    reg = Decl(names, file=fs)
                    fs.decls[names[0]] = reg
                    fs.all_decls.append(reg)
                    for key, val in entries:
                        add_sub(reg, key, [val])
                elif names:
                    dd = add_decl(names, d, d.child_by_field_name("value"))
                    if len(names) == 1:
                        dd.value_roots = _value_roots(d.child_by_field_name("value")) | \
                            _type_names(d.child_by_field_name("type"))
                if names and exported:
                    for nm in names:
                        fs.exports[nm] = nm
        elif t in ("type_alias_declaration", "interface_declaration", "ambient_declaration", "internal_module", "module"):
            return
        else:
            _collect(n, imports_ns, fs.top)

    for c in tree.children:
        t = c.type
        if t == "import_statement":
            continue
        if t != "export_statement":
            declaration(c, False)
            continue
        src_node = c.child_by_field_name("source")
        if src_node is not None:
            if any(x.type == "type" for x in c.children):
                continue
            spec = _str(src_node)
            clause = next((x for x in c.children if x.type == "export_clause"), None)
            ns = next((x for x in c.children if x.type == "namespace_export"), None)
            if clause is not None:
                for s in clause.children:
                    if s.type == "export_specifier" and not any(x.type == "type" for x in s.children):
                        nm, al = s.child_by_field_name("name"), s.child_by_field_name("alias")
                        fs.reexports.append((spec, nm.text.decode(), (al or nm).text.decode()))
            elif ns is not None:
                ident = next((x for x in ns.children if x.type == "identifier"), None)
                fs.reexports.append((spec, "*", ident.text.decode() if ident is not None else "*"))
            else:
                fs.reexports.append((spec, "*", "*"))
            continue
        decl = c.child_by_field_name("declaration")
        value = c.child_by_field_name("value")
        is_default = any(x.type == "default" for x in c.children)
        if decl is not None:
            if decl.type in ("type_alias_declaration", "interface_declaration"):
                continue
            declaration(decl, True, is_default)
        elif value is not None:                                # export default <expression>
            if value.type == "identifier":
                fs.exports["default"] = value.text.decode()
            elif value.type == "class":
                add_class("default", value)
                fs.exports["default"] = "default"
            else:
                add_decl(["default"], value, value).value_roots = _value_roots(value)
                fs.exports["default"] = "default"
        else:
            clause = next((x for x in c.children if x.type == "export_clause"), None)
            if clause is not None and not any(x.type == "type" for x in c.children):
                for s in clause.children:
                    if s.type == "export_specifier" and not any(x.type == "type" for x in s.children):
                        nm, al = s.child_by_field_name("name"), s.child_by_field_name("alias")
                        fs.exports[(al or nm).text.decode()] = nm.text.decode()
    return fs


# ---------------------------------------------------------------- the index
class _Stack(list):
    """The walk's work list; with `parents` it records which symbol pushed each symbol first, with `edges` every symbol
    each symbol pushed."""
    def __init__(self, parents, edges=None):
        super().__init__()
        self.parents, self.edges, self.cur = parents, edges, None

    def append(self, x):
        if self.parents is not None and x not in self.parents:
            self.parents[x] = self.cur
        if self.edges is not None and self.cur is not None and x != self.cur:
            self.edges.setdefault(self.cur, set()).add(x)
        super().append(x)

    def __iadd__(self, xs):
        for x in xs:
            self.append(x)
        return self


class SymbolIndex:
    """Symbols of every non-test node of a graph, and the walk over them."""

    def __init__(self, root: Path, graph):
        self.graph = graph
        self.root = Path(root)
        self.aliases = aliases_for(self.root)
        members: dict[str, list] = defaultdict(list)
        for p in graph.paths:
            members[graph.node(p)].append(p)
        for m, n in graph.variant_of.items():
            if m not in members[n]:
                members[n].append(m)
        self.files: dict[str, list[FileSyms]] = {}
        for node, ms in members.items():
            if _TEST_PATH.search(node):
                continue
            self.files[node] = [parse_file(self.root, m, node) for m in sorted(ms)
                                if (self.root / m).is_file()]
        self.known = set(graph.paths) | set(graph.variant_of)
        self._res: dict = {}
        self._targets: dict = {}
        self.providers_of: dict = defaultdict(list)             # context symbol -> declarations rendering its provider
        self.owners_of: dict = defaultdict(list)                # property name -> owner symbols that have that sub unit
        self.implementers: dict = defaultdict(list)             # interface name -> classes that implement it
        member_names: set = set()
        for node, fl in self.files.items():
            for f in fl:
                member_names |= f.member_names
                for d in f.all_decls:
                    for prop in d.subs:
                        self.owners_of[prop].append((node, d.names[0]))
                    for i in d.implements:
                        self.implementers[i].append((node, d.names[0]))
        for node, fl in self.files.items():                     # `this.f.m()` with no known type for f: guess by name
            for f in fl:
                for d in f.all_decls:
                    if not any(r.startswith("this.") for r, _ in d.recv):
                        continue
                    cls = next((x for x in f.all_decls if x.is_class and x.names[0] == d.owner), None) if d.owner else \
                        (d if d.is_class else None)
                    known = set(cls.field_types) if cls is not None else set()
                    for r, m in sorted(d.recv):
                        if r.startswith("this.") and r[5:] not in known and not (cls is not None and cls.bases):
                            d.props.add(m)
                            d.ref_flags.setdefault(("prop", m), set()).update(d.ref_flags.get(("recv", r, m), {(False, False)}))
        # an unknown receiver matches a name only when one owner defines it and nothing else uses it as a member name
        self.by_name_ok = {m for m, os in self.owners_of.items() if len(os) == 1 and m not in member_names}
        self._owners: dict = {}
        for node, fl in self.files.items():
            for f in fl:
                for d in f.all_decls:
                    for x in sorted(d.providers):
                        for sym in self._resolve_local(f, x):
                            if self._decl(sym) is not None and self._decl(sym).is_context:
                                self.providers_of[sym].append(d)

    # -- resolution
    def _target_node(self, f: FileSyms, spec: str) -> str | None:
        key = (f.path, spec)
        if key not in self._res:
            hit = resolve(spec, f.path, self.known, self.aliases) if spec else None
            self._res[key] = self.graph.node(hit) if hit else None
        n = self._res[key]
        return n if n in self.files else None

    def _decls_of(self, node: str, name: str) -> list:
        return [f.decls[name] for f in self.files.get(node, []) if name in f.decls]

    def _decl(self, sym):
        ds = self._decls_of(*sym)
        return ds[0] if ds else None

    def _all_exports(self, node: str, passed: set, seen: set) -> list:
        """Every symbol a file exports (all its declarations when it has no ES exports)."""
        if node in seen or node not in self.files:
            return []
        seen.add(node)
        passed.add(node)
        out, any_export = [], False
        for f in self.files[node]:
            for name in f.exports:
                any_export = True
                out += self._lookup(node, name, passed, set())
            for spec, orig, as_ in f.reexports:
                any_export = True
                tgt = self._target_node(f, spec)
                if tgt:
                    out += self._all_exports(tgt, passed, seen)
        if not any_export:
            out += [(node, n) for f in self.files[node] for n, d in f.decls.items() if d.owner is None]
        return out

    def _lookup(self, node: str, name: str, passed: set, seen: set, depth: int = 0) -> list:
        """The declarations behind `name` exported from `node`, following barrels; barrels passed through go in `passed`."""
        if depth > 12 or (node, name) in seen or node not in self.files:
            return []
        seen.add((node, name))
        out = []
        for f in self.files[node]:
            if name in f.exports:
                local = f.exports[name]
                if self._decls_of(node, local):
                    out.append((node, local))
                elif local in f.imports:
                    passed.add(node)
                    out += self._follow_import(f, local, passed, seen, depth)
            for spec, orig, as_ in f.reexports:
                tgt = self._target_node(f, spec)
                if not tgt:
                    continue
                if as_ == name and as_ != "*":
                    passed.add(node)
                    out += self._all_exports(tgt, passed, set()) if orig == "*" else self._lookup(tgt, orig, passed, seen, depth + 1)
                elif as_ == "*":
                    got = self._lookup(tgt, name, set(), set(seen), depth + 1)
                    if got:
                        passed.add(node)
                        out += self._lookup(tgt, name, passed, seen, depth + 1)
        return out

    def _ns_of(self, node: str, name: str, depth: int = 0):
        """The module node that export `name` of `node` stands for when it is a namespace (`export * as name from`,
        or `import * as name` re-exported), else None."""
        if depth > 8 or node not in self.files:
            return None
        for f in self.files[node]:
            for spec, orig, as_ in f.reexports:
                if as_ == name and orig == "*":
                    return self._target_node(f, spec)
            local = f.exports.get(name)
            if local is not None and local in f.imports and f.imports[local][1] == "*":
                return self._target_node(f, f.imports[local][0])
            if name in f.exports:
                return None
        for f in self.files[node]:
            for spec, orig, as_ in f.reexports:
                if as_ == "*":
                    tgt = self._target_node(f, spec)
                    got = self._ns_of(tgt, name, depth + 1) if tgt else None
                    if got is not None:
                        return got
        return None

    def _path_targets(self, node: str, paths, files: set, depth: int = 0) -> list:
        """The symbols member paths reach in module `node`: a head that is a nested namespace follows the rest of the
        path (every export when the namespace itself is used whole); any other head is looked up as an export."""
        out, heads = [], {}
        for p in paths:
            heads.setdefault(p[0], []).append(p[1:])
        for head, tails in sorted(heads.items()):
            sub = self._ns_of(node, head) if depth < 6 else None
            if sub is None:
                out += self._lookup(node, head, files, set())
                continue
            if any(not t for t in tails):
                out += self._all_exports(sub, files, set())
            rest = [t for t in tails if t]
            if rest:
                out += self._path_targets(sub, rest, files, depth + 1)
        return out

    def _follow_import(self, f: FileSyms, local: str, passed: set, seen: set, depth: int = 0) -> list:
        spec, imported = f.imports[local]
        tgt = self._target_node(f, spec)
        if not tgt:
            return []
        if imported == "*":
            return self._all_exports(tgt, passed, set())
        return self._lookup(tgt, imported, passed, seen, depth + 1) or [(tgt, None)]

    def _resolve_local(self, f: FileSyms, name: str, passed: set | None = None) -> list:
        """Symbols that `name`, as written in file `f`, stands for: a declaration of the node or an imported name."""
        passed = passed if passed is not None else set()
        if self._decls_of(f.node, name):
            return [(f.node, name)]
        if name in f.imports:
            return self._follow_import(f, name, passed, set())
        return []

    # -- which class a receiver is
    def _resolve_any(self, f: FileSyms, name: str) -> list:
        """Like _resolve_local, also through type-only imports (read only to pick a receiver's class)."""
        got = self._resolve_local(f, name)
        if not got and name in f.type_imports:
            spec, imported = f.type_imports[name]
            tgt = self._target_node(f, spec)
            if tgt:
                got = self._lookup(tgt, imported, set(), set()) if imported != "*" else []
        return [g for g in got if g[1] is not None]

    def _subclasses(self, owner) -> list:
        """Classes that extend `owner`, directly or not (by resolving each class's `extends` name); computed once."""
        sub = getattr(self, "_sub_index", None)
        if sub is None:
            sub = {}
            for node, fl in self.files.items():
                for f in fl:
                    for d in f.all_decls:
                        if d.is_class:
                            for b in d.bases:
                                for t in self._resolve_any(f, b):
                                    sub.setdefault(t, []).append((node, d.names[0]))
            self._sub_index = sub
        out, todo, seen = [], list(sub.get(owner, ())), {owner}
        while todo:
            c = todo.pop()
            if c in seen:
                continue
            seen.add(c)
            out.append(c)
            todo += sub.get(c, ())
        return sorted(out)

    def _recv_owners(self, sym, d: Decl, r: str) -> list:
        """Owners for receiver root `r` used in declaration `d` (of `sym`): `this.field` through the class's field types
       , anything else as `_owners_for`."""
        if not r.startswith("this."):
            return self._owners_for(d.file, r)
        cls = self._decl((sym[0], d.owner)) if d.owner else (d if d.is_class else None)
        out, seen, depth = [], set(), 0
        while cls is not None and depth < 6 and id(cls) not in seen:
            seen.add(id(cls))
            for t in sorted(cls.field_types.get(r[5:], ())):
                for o in self._owners_for(cls.file, t):
                    out += [o] + self._subclasses(o)            # a subclass may override the method at runtime
            if out or not cls.bases:
                break
            base = next(iter(self._resolve_any(cls.file, cls.bases[0])), None)
            cls = self._decl(base) if base else None
            depth += 1
        return out

    def _owners_for(self, f: FileSyms, name: str, depth: int = 0) -> list:
        """Classes / registries a receiver named `name` in file `f` can be."""
        key = (f.path, name)
        if key in self._owners:
            return self._owners[key]
        self._owners[key] = []                                  # a cycle ends here
        out = []
        if "." in name:                                         # `X.m(...)`: what the static method m of class X returns
            x, m = name.split(".", 1)
            for s in self._resolve_any(f, x):
                d = self._decl(s)
                if d is not None and d.is_class and m in d.subs and depth < 4:
                    md = self._decl((s[0], d.subs[m]))
                    for v in sorted(md.value_roots if md is not None else ()):
                        out += self._owners_for(md.file, v, depth + 1)
            self._owners[key] = out
            return out
        for s in self._resolve_any(f, name):
            d = self._decl(s)
            if d is None:
                continue
            if d.is_class or d.subs:
                out.append(s)
            elif depth < 4:
                for v in sorted(d.value_roots):
                    out += self._owners_for(d.file, v, depth + 1)
        if not out:
            out = list(self.implementers.get(name, ()))
        self._owners[key] = out
        return out

    def _method_units(self, owner, m: str, depth: int = 0) -> list:
        d = self._decl(owner)
        if d is None:
            return []
        if m in (ALL_ENTRIES, ANY_ENTRY):                       # registries only, not a class's methods
            return [(owner[0], u) for _, u in sorted(d.subs.items())] if d.subs and not d.is_class else []
        if m in d.subs:
            return [(owner[0], d.subs[m])]
        out = []
        if depth < 8:
            for b in d.bases:
                for s in self._resolve_any(d.file, b):
                    out += self._method_units(s, m, depth + 1)
        return out

    # -- the edges out of one symbol
    def targets(self, sym, skip=frozenset()) -> tuple[list, set]:
        """(symbols used by `sym`, files passed through or reached without a symbol). `skip`: kinds of reference to leave out."""
        key = (sym, skip)
        if key in self._targets:
            return self._targets[key]
        node, name = sym
        out, files = [], set()
        for d in (self._decls_of(node, name) if name != "<top>" else [f.top for f in self.files.get(node, [])]):
            f = d.file
            out_d, files_d = self._decl_targets(f, d, skip)
            out += out_d; files |= files_d
        self._targets[key] = (out, files)
        return out, files

    def edge_targets(self, sym, skip=frozenset()) -> set:
        """Symbols one step from `sym`: what it uses by name plus the methods it calls on a known class or `this` (the by-name
        property edges, which depend on the walk's state, are not included)."""
        node, name = sym
        out = {t for t in self.targets(sym, skip)[0] if t[1] is not None}
        ds = (self._decls_of(node, name) if name not in (None, "<top>")
              else [f.top for f in self.files.get(node, [])] if name == "<top>" else [])
        for d in ds:
            for r, m in sorted(d.recv):
                if not d.skipped(("recv", r, m), skip):
                    for o in self._recv_owners(sym, d, r):
                        out.update(self._method_units(o, m))
            if d.this_props:
                own = (node, d.owner) if d.owner else (sym if d.is_class else None)
                if own is not None:
                    for m in sorted(d.this_props):
                        if not d.skipped(("this", m), skip):
                            out.update(self._method_units(own, m))
        return out

    def edge_kind(self, a, b) -> str:
        """"plain", "conditional", "deferred" or "both" for the step a -> b: plain when some use of b in a is neither inside a
        condition nor in a deferred callback; an edge this cannot see (a by-name property edge) is "plain"."""
        if b not in self.edge_targets(a):
            return "conditional" if self._by_name_text(b) else "plain"
        if b in self.edge_targets(a, frozenset({"conditional", "deferred"})):
            return "plain"
        if b in self.edge_targets(a, frozenset({"deferred"})):
            return "conditional"
        if b in self.edge_targets(a, frozenset({"conditional"})):
            return "deferred"
        return "both"

    def _by_name_text(self, b) -> str | None:
        """For a sub unit reached by name from an unknown receiver: `receiver unknown: .m (one of N owners)` when the
        name is not unique (several owners define it, or an object literal / interface uses it); None otherwise."""
        d = self._decl(b)
        if d is None or d.owner is None:
            return None
        m = b[1][len(d.owner) + 1:]
        od = self._decl((b[0], d.owner))
        if m in self.by_name_ok or (od is not None and m in od.always):
            return None
        n = len(self.owners_of.get(m, ()))
        if n <= 1:
            return _shorten(f"receiver unknown: .{m} (also a plain object key)")
        return _shorten(f"receiver unknown: .{m} (one of {n} owners)")

    def _key_targets(self, sym, d: Decl, key) -> set:
        """The symbols one reference key of declaration `d` (of `sym`) leads to, as `edge_targets` resolves them."""
        f, files = d.file, set()
        if isinstance(key, str):
            if key in f.imports and f.imports[key][1] == "*":
                tgt = self._target_node(f, f.imports[key][0])
                return set(self._all_exports(tgt, files, set())) if tgt else set()
            return set(self._resolve_local(f, key, files))
        kind = key[0]
        if kind == "ns" and key[1] in f.imports:
            tgt = self._target_node(f, f.imports[key[1]][0])
            return set(self._lookup(tgt, key[2], files, set())) if tgt else set()
        if kind == "dyn":
            tgt = self._target_node(f, key[1])
            return set(self._all_exports(tgt, files, set())) if tgt else set()
        if kind == "recv":
            out = set()
            for o in self._recv_owners(sym, d, key[1]):
                out.update(self._method_units(o, key[2]))
            return out
        if kind == "this":
            own = (sym[0], d.owner) if d.owner else (sym if d.is_class else None)
            return set(self._method_units(own, key[1])) if own is not None else set()
        return set()

    def _decl_targets(self, f: FileSyms, d: Decl, skip=frozenset()):
        out, files = [], set()
        for name in sorted(d.refs | d.jsx):
            if d.skipped(name, skip):
                continue
            if name in f.imports and f.imports[name][1] == "*":
                spec = f.imports[name][0]
                tgt = self._target_node(f, spec)
                if tgt:
                    out += self._all_exports(tgt, files, set())
                continue
            if name in f.imports and name not in d.bare_names and d.paths.get(name):
                spec, imported = f.imports[name]                # a named import of a namespace, used as `name.x`
                tgt = self._target_node(f, spec)
                ns = self._ns_of(tgt, imported) if tgt else None
                if ns is not None:
                    files.add(tgt)
                    out += self._path_targets(ns, sorted(d.paths[name]), files)
                    continue
            out += self._resolve_local(f, name, files)
        for ns, ms in d.members.items():
            if ns not in f.imports:
                continue
            tgt = self._target_node(f, f.imports[ns][0])
            if not tgt:
                continue
            files.add(tgt)
            for m in sorted(ms):
                if not d.skipped(("ns", ns, m), skip):
                    ps = sorted(p for p in d.paths.get(ns, ()) if p and p[0] == m) or [(m,)]
                    out += self._path_targets(tgt, ps, files)
        for spec in sorted(d.dyn):
            if d.skipped(("dyn", spec), skip):
                continue
            tgt = self._target_node(f, spec)
            if tgt:
                out += self._all_exports(tgt, files, set())
        for spec in sorted(d.bare):
            tgt = self._target_node(f, spec)
            if tgt:
                files.add(tgt)
        return out, files

    def _context_targets(self, sym):
        """What the declarations rendering the provider of context `sym` use, not counting JSX element names."""
        out, files = [], set()
        for d in self.providers_of.get(sym, []):
            for name in sorted(d.provider_refs):
                out += self._resolve_local(d.file, name, files)
        return out, files

    # -- the walk
    def reach(self, starts, stop=frozenset(), seen_out: set | None = None, parents_out: dict | None = None,
              edges_out: dict | None = None, skip=frozenset()) -> set[str]:
        """Files (nodes) reached from every declaration of the start nodes. A node in `stop` that is not a start is
        included but not expanded. `seen_out`, when given, receives every (node, declaration name) symbol the walk visited.
        `parents_out`, when given, receives for each symbol the symbol whose edge first led to it (None for a start):
        the reason a unit belongs to the reachable set. `edges_out`, when given, receives for each symbol the set of symbols
        its edges led to (every edge, not only the first). `skip`: a subset of {"conditional", "deferred"}; a reference whose
        every use is of a skipped kind makes no edge (default: nothing skipped)."""
        skip = frozenset(skip)
        starts = [self.graph.node(s) for s in starts]
        stop = {self.graph.node(s) for s in stop} - set(starts)
        reached: set[str] = set()
        seen: set = set()
        stack = _Stack(parents_out, edges_out)
        props_seen: set = set()
        owners: dict = {}                                       # reached class / registry symbol -> its Decl

        def reach_file(node):
            if node in reached or node not in self.files:
                return
            reached.add(node)
            if node not in stop:
                stack.append((node, "<top>"))

        for n in starts:
            if n in self.files:
                reach_file(n)
                stack += [(n, nm) for f in self.files[n] for nm in f.decls]
        while stack:
            sym = stack.pop()
            stack.cur = sym
            if sym in seen:
                continue
            seen.add(sym)
            node, name = sym
            if node in stop:
                reach_file(node)
                continue
            if name is not None:
                reach_file(node)
            tg, files = self.targets(sym, skip) if name is not None else ([], set())
            for fn in sorted(files):
                reach_file(fn)
            for t in tg:
                if t[1] is None:
                    reach_file(t[0])                        # a name that could not be found: the file is still reached
                else:
                    stack.append(t)
            ds = (self._decls_of(node, name) if name not in (None, "<top>")
                  else [f.top for f in self.files.get(node, [])] if name == "<top>" else [])
            for d in ds:
                for r, m in sorted(d.recv):
                    if d.skipped(("recv", r, m), skip):
                        continue
                    for o in self._recv_owners(sym, d, r):
                        stack += self._method_units(o, m)
                if d.this_props:
                    own = (node, d.owner) if d.owner else (sym if d.is_class else None)
                    if own is not None:
                        for m in sorted(d.this_props):
                            if not d.skipped(("this", m), skip):
                                stack += self._method_units(own, m)
                for p in sorted(d.props - props_seen):
                    if d.skipped(("prop", p), skip) or p in d.file.callback_props:
                        continue                               # a callback prop names no method
                    if p not in self.by_name_ok and (p not in d.called or p in BUILTIN_NAMES):
                        continue                               # a guess only for a call, never for a built-in name
                    props_seen.add(p)
                    if p in self.owners_of:                    # every owner, not only a unique one
                        for o in self.owners_of.get(p, ()):
                            if o in owners:
                                stack.append((o[0], owners[o].subs[p]))
                if d.subs and sym not in owners:
                    owners[sym] = d
                    for p, unit in d.subs.items():
                        if p in d.always or p in props_seen:
                            stack.append((node, unit))
            if name not in (None, "<top>"):
                d = self._decl(sym)
                if d is not None and d.is_context:
                    ctg, cfiles = self._context_targets(sym)
                    for fn in sorted(cfiles):
                        reach_file(fn)
                    stack += [t for t in ctg if t[1] is not None]
        if seen_out is not None:
            seen_out |= seen
        return reached

def build_symbols(root: Path, graph) -> SymbolIndex:
    return SymbolIndex(root, graph)
