"""Framework adapters: find a front end's entry points, the routes and screens a user navigates to.

Each framework declares routes its own way, so each gets a small adapter; everything downstream
(rendering, reachable sets, features) is shared. Two kinds:

  file-based   the route is the file path        nextjs-app, nextjs-pages, expo-router, remix
  code-based   the route is declared in code     react-router (<Route>, createBrowserRouter),
                                                 react-navigation (<X.Screen name component>)

For code-based routes the component is resolved to the file that defines it, through tsconfig
aliases and barrel files. A route whose component cannot be resolved (it comes from a package, or
is computed) is kept with file=None, so `appxray init` can report it rather than silently drop it.

Detection reads package.json at the repo root. Unknown setups fall back to `manual`: globs from
`pages: extra:` in .appxray/config.yaml."""
from __future__ import annotations

import fnmatch
import json
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import scan_js

ADAPTERS = ("nextjs-app", "nextjs-pages", "expo-router", "remix", "react-router", "react-navigation", "grafana-routes", "manual")
_NOT_PAGES = re.compile(r"\.(test|spec|stories)\.[jt]sx?$")
_TEST_PATH = re.compile(r"(^|/)(__tests__|__mocks__|__e2e__|e2e|tests?)/|\.(test|spec|stories)\.[jt]sx?$")
GRAFANA_ROUTES_FILE = "public/app/routes/routes.tsx"
_PLATFORM = re.compile(r"\.(web|native|ios|android)$")


@dataclass(frozen=True)
class RouteEntry:
    framework: str
    route: str              # URL path ("/profile/[id]") or, for react-navigation, the screen name
    file: str | None        # repo-relative file of the page/screen component; None = unresolved
    declared_in: str        # where the route is declared (the page file itself for file-based routers)
    line: int
    note: str = ""          # why file is None (a redirect, runtime routes), when known


@dataclass
class Detection:
    frameworks: list[tuple[str, str]]                    # (adapter, evidence)
    route_entries: list[RouteEntry] = field(default_factory=list)

    @property
    def unresolved(self) -> list[RouteEntry]:
        return [e for e in self.route_entries if e.file is None]


# ---------------------------------------------------------------- detection
def _deps(root: Path) -> dict:
    try:
        pkg = json.loads((root / "package.json").read_text())
    except (OSError, ValueError):
        return {}
    out = {}
    for k in ("dependencies", "devDependencies", "peerDependencies"):
        out.update(pkg.get(k) or {})
    return out


def _dir(root: Path, *names: str) -> str | None:
    return next((n for n in names if (root / n).is_dir()), None)


def detect(root: Path) -> list[tuple[str, str]]:
    """Which adapters apply, with the evidence for each. Several can apply (Next app + pages)."""
    root = Path(root)
    deps, out = _deps(root), []
    if "next" in deps:
        app = _dir(root, "app", "src/app")
        if app and any(p.stem == "page" for p in (root / app).rglob("page.*")):
            out.append(("nextjs-app", f"`next` in package.json and {app}/**/page.*"))
        pages = _dir(root, "pages", "src/pages")
        if pages:
            out.append(("nextjs-pages", f"`next` in package.json and {pages}/"))
    if "expo-router" in deps:
        out.append(("expo-router", "`expo-router` in package.json"))
    remix = any(k.startswith("@remix-run/") for k in deps)
    if remix:
        out.append(("remix", "`@remix-run/*` in package.json"))
    if any(k.startswith("@react-navigation/") for k in deps):
        out.append(("react-navigation", "`@react-navigation/*` in package.json"))
    grafana = root / GRAFANA_ROUTES_FILE
    is_grafana = grafana.is_file() and b"getAppRoutes" in grafana.read_bytes()
    if is_grafana:
        out.append(("grafana-routes", f"{GRAFANA_ROUTES_FILE} declares getAppRoutes"))
    elif not remix and ("react-router" in deps or "react-router-dom" in deps):
        out.append(("react-router", "`react-router(-dom)` in package.json"))
    return out or [("manual", "no known router in package.json")]


# ---------------------------------------------------------------- file-based routers
def _repo_files(root: Path) -> list[str]:
    out = []
    for p in scan_js.candidates(root, untracked=True):
        rel = p.relative_to(root)
        if not (scan_js.SKIP & set(rel.parts[:-1])) and not rel.name.endswith(".d.ts"):
            out.append(rel.as_posix())
    return out


def _under(files: list[str], base: str):
    for f in files:
        if f.startswith(base + "/") and not _NOT_PAGES.search(f):
            yield f, f[len(base) + 1:]


def _route(segs: list[str]) -> str:
    return "/" + "/".join(segs)


def _nextjs_app(root, files):
    base = _dir(root, "app", "src/app")
    for f, rel in _under(files, base) if base else ():
        *dirs, name = rel.split("/")
        if posixpath.splitext(name)[0] != "page":
            continue
        if any(d.startswith("_") or d.startswith("(.") for d in dirs):   # private folders, intercepted routes
            continue
        segs = [d for d in dirs if not (d.startswith("(") and d.endswith(")")) and not d.startswith("@")]
        yield RouteEntry("nextjs-app", _route(segs), f, f, 1)


def _nextjs_pages(root, files):
    base = _dir(root, "pages", "src/pages")
    for f, rel in _under(files, base) if base else ():
        parts = posixpath.splitext(rel)[0].split("/")
        if parts[0] == "api" or parts[-1] in ("_app", "_document", "_error"):
            continue
        if parts[-1] == "index":
            parts = parts[:-1]
        yield RouteEntry("nextjs-pages", _route(parts), f, f, 1)


def _expo_router(root, files):
    base, seen = _dir(root, "app", "src/app"), set()
    for f, rel in _under(files, base) if base else ():
        parts = _PLATFORM.sub("", posixpath.splitext(rel)[0]).split("/")
        if any(p.startswith(("_", "+")) or "+" in p for p in parts):  # layouts, +not-found, +html, x+api
            continue
        segs = [p for p in parts if not (p.startswith("(") and p.endswith(")"))]
        if segs and segs[-1] == "index":
            segs = segs[:-1]
        route = _route(segs)
        if route not in seen:                      # settings.tsx and settings.web.tsx are one route
            seen.add(route)
            yield RouteEntry("expo-router", route, f, f, 1)


def _remix(root, files):
    for f, rel in _under(files, "app/routes"):
        parts = rel.split("/")
        if len(parts) == 1:
            stem = posixpath.splitext(parts[0])[0]
        elif len(parts) == 2 and posixpath.splitext(parts[1])[0] == "route":
            stem = parts[0]
        else:
            continue
        segs = []
        for s in stem.split("."):
            if s.startswith("_"):                  # _index, pathless layouts (_auth)
                continue
            s = s.rstrip("_")
            segs.append("*" if s == "$" else ":" + s[1:] if s.startswith("$") else s)
        yield RouteEntry("remix", _route(segs), f, f, 1)


# ---------------------------------------------------------------- code-based routers
class _Code:
    """Parsed repo for code-based adapters: FileInfo per file plus alias config, built once."""

    def __init__(self, root: Path):
        self.root = root
        self.files = scan_js.scan_repo(root, untracked=True)
        self.by = {f.path: f for f in self.files}
        self.aliases = scan_js.aliases_for(root)

    def trees(self, needle: bytes):
        for f in self.files:
            if _TEST_PATH.search(f.path):          # tests render screens too; they are not routes
                continue
            src = (self.root / f.path).read_bytes()
            if needle in src:
                yield f, scan_js._parser(self.root / f.path).parse(src).root_node

    def component_file(self, f, name: str) -> str | None:
        """The file that defines identifier `name` as used in file `f`."""
        for spec, names in f.raw_imports:
            for imported, local in names:
                if local != name:
                    continue
                tgt = scan_js.resolve(spec, f.path, self.by.keys(), self.aliases)
                if tgt is None:
                    return None                    # from a package
                if imported in ("default", "*"):
                    return tgt
                hits = scan_js.origin(self.by, self.aliases, tgt, imported)
                return hits[0] if hits else tgt
        if name in f.methods or name in f.types:   # defined in this file
            return f.path
        return None


def _text(n) -> str:
    return n.text.decode()


def _attrs(el) -> dict:
    """JSX attributes of an opening/self-closing element: name -> value node (None for bare `index`)."""
    out = {}
    for a in el.children:
        if a.type == "jsx_attribute":
            key = next((c for c in a.children if c.type == "property_identifier"), None)
            if key is not None:
                vals = [c for c in a.children if c.type not in ("property_identifier", "=")]
                out[_text(key)] = vals[0] if vals else None
    return out


def _unwrap(v):
    """{X} -> X ; "x" -> string node ; () => X -> X."""
    if v is not None and v.type == "jsx_expression":
        v = next((c for c in v.children if c.is_named), None)
    if v is not None and v.type == "arrow_function":
        v = v.child_by_field_name("body")
    return v


def _string(v) -> str | None:
    v = _unwrap(v)
    if v is not None and v.type in ("string", "template_string"):
        return _text(v)[1:-1]
    return None


def _component_name(v) -> str | None:
    """element={<X />}, Component={X}, component={X}, getComponent={() => X}."""
    v = _unwrap(v)
    if v is None:
        return None
    if v.type == "identifier":
        return _text(v)
    if v.type == "jsx_self_closing_element":
        nm = v.child_by_field_name("name")
        return _text(nm) if nm is not None and nm.type == "identifier" else None
    if v.type == "jsx_element":
        op = v.child_by_field_name("open_tag")
        nm = op.child_by_field_name("name") if op is not None else None
        return _text(nm) if nm is not None and nm.type == "identifier" else None
    return None


def _join(parent: str, child: str | None) -> str:
    if child is None:
        return parent or "/"
    if child.startswith("/"):
        return child
    return posixpath.join(parent or "/", child)


def _walk(node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.children))


def _react_navigation(code: _Code):
    for f, tree in code.trees(b"Screen"):
        for n in _walk(tree):
            if n.type not in ("jsx_self_closing_element", "jsx_opening_element"):
                continue
            nm = n.child_by_field_name("name")
            if nm is None or not (_text(nm) == "Screen" or _text(nm).endswith(".Screen")):
                continue
            a = _attrs(n)
            name = _string(a.get("name"))
            if name is None:
                continue
            if not ({"component", "getComponent"} & a.keys()) and n.type == "jsx_self_closing_element":
                continue                           # a <Layout.Screen name=…/>, not a navigation screen
            comp = _component_name(a.get("component") or a.get("getComponent"))
            file = code.component_file(f, comp) if comp else None
            yield RouteEntry("react-navigation", name, file, f.path, n.start_point[0] + 1)


def _react_router(code: _Code):
    for f, tree in code.trees(b"Route"):
        yield from _rr_jsx(code, f, tree, "")
    for f, tree in code.trees(b"Router("):
        for n in _walk(tree):
            if n.type == "call_expression" and _text(n.child_by_field_name("function")).endswith(
                    ("createBrowserRouter", "createHashRouter", "createMemoryRouter", "useRoutes")):
                args = n.child_by_field_name("arguments")
                arr = next((c for c in args.children if c.type == "array"), None) if args else None
                if arr is not None:
                    yield from _rr_objects(code, f, arr, "")


def _rr_jsx(code, f, node, parent):
    for c in node.children:
        if c.type in ("jsx_element", "jsx_self_closing_element"):
            op = c.child_by_field_name("open_tag") if c.type == "jsx_element" else c
            nm = op.child_by_field_name("name") if op is not None else None
            if nm is not None and _text(nm) == "Route":
                a = _attrs(op)
                path = _join(parent, _string(a.get("path")))
                comp = _component_name(a.get("element") or a.get("Component") or a.get("component"))
                if comp:
                    yield RouteEntry("react-router", path, code.component_file(f, comp), f.path, op.start_point[0] + 1)
                if c.type == "jsx_element":
                    yield from _rr_jsx(code, f, c, path)
                continue
        yield from _rr_jsx(code, f, c, parent)


def _rr_objects(code, f, arr, parent):
    for obj in arr.children:
        if obj.type != "object":
            continue
        props = {}
        for p in obj.children:
            if p.type == "pair":
                k = p.child_by_field_name("key")
                props[_text(k).strip("'\"")] = p.child_by_field_name("value")
        path = _join(parent, _string(props.get("path")))
        comp = _component_name(props.get("element") or props.get("Component"))
        if comp:
            yield RouteEntry("react-router", path, code.component_file(f, comp), f.path, obj.start_point[0] + 1)
        kids = props.get("children")
        if kids is not None and kids.type == "array":
            yield from _rr_objects(code, f, kids, path)


# ---------------------------------------------------------------- grafana-routes
def _grafana_routes(code: _Code):
    """Grafana lists routes as objects `{path, component}` inside getAppRoutes() in routes.tsx, in nested helper
    arrays (`...getAlertingRoutes()`, `proxied({...})`) and behind conditions. Every object with a `path` is a route.
    The screen is the file of the first `import('…')` in its `component`, or of the component it names or renders."""
    f = code.by.get(GRAFANA_ROUTES_FILE)
    if f is None:
        return
    tree = scan_js._parser(code.root / f.path).parse((code.root / f.path).read_bytes()).root_node
    fn = next((n for n in _walk(tree) if n.type == "function_declaration"
               and _text(n.child_by_field_name("name")) == "getAppRoutes"), None)
    if fn is not None:
        yield from _grafana_scan(code, f, fn, 0, set())


def _grafana_path(code, f, v) -> str:
    got = _const_value(code, f, v)
    if got is not None:
        return got
    return (_string(v) if v is not None and v.type in ("string", "template_string") else None) or (_text(v) if v is not None else "")


def _const_decl(code, f, name):
    """(file, value node) of the top-level `const name = …` that `name` in file `f` stands for (here or imported)."""
    for path in (f.path, code.component_file(f, name)):
        if path is None or path not in code.by or not (code.root / path).is_file():
            continue
        tree = scan_js._parser(code.root / path).parse((code.root / path).read_bytes()).root_node
        for d in _walk(tree):
            if d.type == "variable_declarator" and _text(d.child_by_field_name("name")) == name:
                val = d.child_by_field_name("value")
                while val is not None and val.type in ("as_expression", "satisfies_expression", "parenthesized_expression"):
                    val = val.named_children[0] if val.named_children else None
                return code.by[path], val
    return None, None


def _func_decl(code, f, name):
    """(file, [parameter names], returned expression node) of a function `name` (here or imported) whose body is one
    `return <expression>` (or an arrow function with an expression body). None when it is anything else."""
    for path in (f.path, code.component_file(f, name)):
        if path is None or path not in code.by or not (code.root / path).is_file():
            continue
        tree = scan_js._parser(code.root / path).parse((code.root / path).read_bytes()).root_node
        for d in _walk(tree):
            fn = None
            if d.type == "function_declaration" and _text(d.child_by_field_name("name")) == name:
                fn = d
            elif d.type == "variable_declarator" and _text(d.child_by_field_name("name")) == name:
                val = d.child_by_field_name("value")
                fn = val if val is not None and val.type in ("arrow_function", "function_expression", "function") else None
            if fn is None:
                continue
            params = fn.child_by_field_name("parameters")
            names = []
            for p in (params.named_children if params is not None else []):
                pat = p.child_by_field_name("pattern") or p
                if pat.type != "identifier":
                    return None
                names.append(_text(pat))
            body = fn.child_by_field_name("body")
            if body is None:
                return None
            if body.type != "statement_block":
                return code.by[path], names, body
            stmts = [c for c in body.named_children if c.type != "comment"]
            if len(stmts) == 1 and stmts[0].type == "return_statement" and stmts[0].named_children:
                return code.by[path], names, stmts[0].named_children[0]
            return None
    return None


def _const_value(code, f, v, depth: int = 0, env: dict | None = None) -> str | None:
    """The string a path expression always has: a literal, a template whose parts are constants, a `const` string, or
    `X.Key` of a `const X = {Key: …}` object (optionally `as const`), here or imported. None when it is not constant."""
    if v is None or depth > 6:
        return None
    while v.type in ("parenthesized_expression", "as_expression", "satisfies_expression") and v.named_children:
        v = v.named_children[0]
    if v.type == "string":
        return _string(v)
    if v.type == "call_expression":              # f('x'): the function's one returned expression, its parameters filled in
        fn, args = v.child_by_field_name("function"), v.child_by_field_name("arguments")
        if fn is None or fn.type != "identifier" or args is None:
            return None
        vals = [_const_value(code, f, a, depth + 1, env) for a in args.named_children]
        decl = _func_decl(code, f, _text(fn))
        if decl is None or None in vals or len(vals) < len(decl[1]):
            return None
        g, names, expr = decl
        return _const_value(code, g, expr, depth + 1, dict(zip(names, vals)))
    if v.type == "template_string":
        out = ""
        for c in v.children:
            if c.type == "string_fragment":
                out += _text(c)
            elif c.type == "template_substitution":
                inner = next((x for x in c.children if x.is_named), None)
                got = _const_value(code, f, inner, depth + 1, env)
                if got is None:
                    return None
                out += got
            elif c.type not in ("`",):
                return None
        return out
    if v.type == "identifier":
        if env and _text(v) in env:
            return env[_text(v)]
        g, val = _const_decl(code, f, _text(v))
        return _const_value(code, g, val, depth + 1) if g is not None else None
    if v.type == "member_expression":
        obj, prop = v.child_by_field_name("object"), v.child_by_field_name("property")
        if obj is None or prop is None or obj.type != "identifier":
            return None
        g, val = _const_decl(code, f, _text(obj))
        if g is None or val is None or val.type != "object":
            return None
        for pr in val.children:
            if pr.type == "pair" and _text(pr.child_by_field_name("key")).strip("'\"") == _text(prop):
                return _const_value(code, g, pr.child_by_field_name("value"), depth + 1)
    return None


def _grafana_scan(code, f, scope, depth, seen):
    stack = [scope]
    while stack:
        n = stack.pop()
        if n.type == "object":
            props = {}
            for p in n.children:
                if p.type == "pair":
                    props[_text(p.child_by_field_name("key")).strip("'\"")] = p.child_by_field_name("value")
            if "path" in props:
                path = _grafana_path(code, f, props["path"])
                file, note = _grafana_component(code, f, props.get("component"))
                pv = props["path"]
                if pv.type == "call_expression" and _const_value(code, f, pv) is None:      # never use the call's text as a route
                    fn = pv.child_by_field_name("function")
                    yield RouteEntry("grafana-routes", f"<{_text(fn) if fn is not None else 'call'}(...)>", None, f.path,
                                     pv.start_point[0] + 1, "route path is a call that is not constant (not read)")
                    continue
                yield RouteEntry("grafana-routes", path, file, f.path, props["path"].start_point[0] + 1, note)
                continue
        elif n.type == "spread_element":
            arg = next((c for c in n.children if c.is_named), None)
            if arg is not None and arg.type == "call_expression":
                yield from _grafana_spread(code, f, arg, depth, seen)
                continue
            if arg is not None and arg.type == "identifier":
                yield RouteEntry("grafana-routes", f"<{_text(arg)}>", None, f.path, n.start_point[0] + 1,
                                 "routes added at runtime (not read)")
                continue
        stack.extend(reversed(n.children))


def _grafana_spread(code, f, call, depth, seen):
    fn = call.child_by_field_name("function")
    name = _text(fn) if fn is not None and fn.type == "identifier" else None
    target = None
    if name:
        for spec, names in f.raw_imports:
            for imported, local in names:
                if local == name:
                    tgt = scan_js.resolve(spec, f.path, code.by.keys(), code.aliases)
                    target = (tgt, imported) if tgt else None
    line = call.start_point[0] + 1
    if target is None and name and any(d.type == "function_declaration" and _text(d.child_by_field_name("name")) == name
                                       for d in scan_js._parser(code.root / f.path).parse((code.root / f.path).read_bytes()).root_node.children):
        target = (f.path, name)                                          # a function in the same file
    if target is None or depth >= 3 or target in seen:
        why = "plugin routes, added at runtime" if name and "Plugin" in name else "routes from a package or too deep (not read)"
        yield RouteEntry("grafana-routes", "<plugin routes>" if "plugin" in why else f"<{name or 'spread'}>", None, f.path, line, why)
        return
    tf = code.by.get(target[0])
    src = (code.root / target[0]).read_bytes()
    tree = scan_js._parser(code.root / target[0]).parse(src).root_node
    fdecl = next((n for n in _walk(tree) if n.type in ("function_declaration", "variable_declarator")
                  and n.child_by_field_name("name") is not None and _text(n.child_by_field_name("name")) == target[1]), None)
    if fdecl is None or tf is None:
        yield RouteEntry("grafana-routes", f"<{name}>", None, f.path, line, "routes function not found (not read)")
        return
    yield from _grafana_scan(code, tf, fdecl, depth + 1, seen | {target})
    returned = {_text(r.named_children[0]) for r in _walk(fdecl)       # `return profileRoutes` -> a module-level array
                if r.type == "return_statement" and r.named_children and r.named_children[0].type == "identifier"}
    for d in tree.children:
        for v in ([d] + list(d.children)):
            if v.type == "lexical_declaration":
                for dd in v.children:
                    if dd.type == "variable_declarator" and _text(dd.child_by_field_name("name")) in returned:
                        yield from _grafana_scan(code, tf, dd, depth + 1, seen | {target})


def _first_import(n) -> str | None:
    for x in _walk(n):
        if x.type == "call_expression":
            fn = x.child_by_field_name("function")
            if fn is not None and fn.type == "import":
                args = x.child_by_field_name("arguments")
                first = next((c for c in args.children if c.type == "string"), None) if args else None
                if first is not None:
                    return scan_js._str(first)
    return None


def _grafana_component(code, f, v):
    """(file, note) of a route's `component` value."""
    if v is None:
        return None, "no component"
    spec = _first_import(v)
    if spec:
        tgt = scan_js.resolve(spec, f.path, code.by.keys(), code.aliases)
        return (tgt, "") if tgt else (None, f"import('{spec}') is not in the repo")
    if v.type == "identifier":
        name = _text(v)
        tree = scan_js._parser(code.root / f.path).parse((code.root / f.path).read_bytes()).root_node
        for d in _walk(tree):                                           # defined in this file: const X = Safe…(() => import())
            if d.type == "variable_declarator" and _text(d.child_by_field_name("name")) == name:
                spec = _first_import(d)
                if spec:
                    tgt = scan_js.resolve(spec, f.path, code.by.keys(), code.aliases)
                    return (tgt, "") if tgt else (None, f"import('{spec}') is not in the repo")
        file = code.component_file(f, name)
        return (file, "") if file else (None, f"{name} comes from a package or is not found")
    for x in _walk(v):                                                  # () => <Landing …/> renders a component
        if x.type in ("jsx_self_closing_element", "jsx_opening_element"):
            nm = x.child_by_field_name("name")
            if nm is not None and nm.type == "identifier":
                file = code.component_file(f, _text(nm))
                if file:
                    return file, ""
                return None, f"redirect or element from a package ({_text(nm)})"
    return None, "inline component without a screen file"


# ---------------------------------------------------------------- entry
_FILE_BASED = {"nextjs-app": _nextjs_app, "nextjs-pages": _nextjs_pages, "expo-router": _expo_router, "remix": _remix}
_CODE_BASED = {"react-router": _react_router, "react-navigation": _react_navigation, "grafana-routes": _grafana_routes}


def find_route_entries(root: Path, framework: str | None = None, extra: list[str] | None = None) -> Detection:
    """Detect the framework (or use `framework` from config) and list its entry points.
    `extra` globs (repo-relative) add entry points the detector cannot see."""
    root = Path(root).resolve()
    if framework is not None and framework not in ADAPTERS:
        raise ValueError(f"unknown framework {framework!r}; expected one of {', '.join(ADAPTERS)}")
    frameworks = [(framework, "set in config")] if framework else detect(root)
    files = _repo_files(root)
    det, code = Detection(frameworks), None
    for name, _ in frameworks:
        if name in _FILE_BASED:
            det.route_entries += _FILE_BASED[name](root, files)
        elif name in _CODE_BASED:
            code = code or _Code(root)
            det.route_entries += _CODE_BASED[name](code)
    for pat in extra or []:
        det.route_entries += [RouteEntry("manual", f, f, f, 1) for f in files if fnmatch.fnmatch(f, pat)]
    return det


# ---------------------------------------------------------------- the shell: app roots and Next layouts
SHELL_CANDIDATES = ("index", "App", "src/index", "src/main", "src/App")
_LAYOUT_STEMS = ("layout", "template", "loading", "error", "not-found")


def _stem_of(path: str) -> str:
    """`src/App.native.tsx` -> `src/App`; `a/layout.tsx` -> `a/layout`."""
    return scan_js.variant_key(posixpath.splitext(path)[0] + ".x")[0]


def app_roots(paths) -> list[str]:
    """Whichever of `index`, `App`, `src/index`, `src/main`, `src/App` exist as source files (any extension, platform
    variants allowed), in that order. `paths` are repo-relative file paths."""
    src = [p for p in sorted(paths) if p.endswith(scan_js.EXTS)]
    out = []
    for base in SHELL_CANDIDATES:
        out += [p for p in src if _stem_of(p) == base and p not in out]
    return out


def next_app_base(route_entries) -> str | None:
    """The app-router directory ("app" or "src/app") of the Next entry points, if there are any."""
    files = [e.file for e in route_entries if e.framework == "nextjs-app" and e.file]
    for base in ("app", "src/app"):
        if files and all(f.startswith(base + "/") for f in files):
            return base
    return None


def next_layout_files(paths, base: str) -> dict[str, list[str]]:
    """Layout, template, loading, error and not-found files under the app router `base`, by directory
    (`base` itself for the root ones)."""
    out: dict[str, list[str]] = {}
    for p in sorted(paths):
        if p.startswith(base + "/") and p.endswith(scan_js.EXTS) and posixpath.basename(_stem_of(p)) in _LAYOUT_STEMS:
            out.setdefault(posixpath.dirname(p), []).append(p)
    return out


# ---------------------------------------------------------------- URLs of react-navigation screens
class AmbiguousUrlMap(ValueError):
    """Two different object literals map the same, largest number of screen names to URLs."""


def _url_value(v) -> str | None:
    """"/x" or ["/x", "/y"] (every string starting with "/") -> the first URL; anything else -> None."""
    if v is None:
        return None
    if v.type == "string":
        t = scan_js._str(v)
        return t if t and t.startswith("/") else None
    if v.type == "array":
        items = [c for c in v.children if c.type not in ("[", "]", ",", "comment")]
        urls = [scan_js._str(c) if c.type == "string" else None for c in items]
        return urls[0] if urls and all(u and u.startswith("/") for u in urls) else None
    return None


def screen_urls(root: Path, route_entries) -> dict[str, str]:
    """React Navigation screen name -> URL, from the object literal that maps the most screen names (at least half of
    them) to a string or an array of strings starting with "/" (the first string is the URL). Another literal with the
    same count and a different mapping is an `AmbiguousUrlMap`. No such literal -> {}."""
    root = Path(root)
    names = {e.route for e in route_entries if e.framework == "react-navigation"}
    if not names:
        return {}
    found: list[dict] = []
    for p in scan_js.candidates(root, untracked=True):
        rel = p.relative_to(root)
        if scan_js.SKIP & set(rel.parts[:-1]) or rel.name.endswith(".d.ts") or _TEST_PATH.search(rel.as_posix()):
            continue
        src = p.read_bytes()
        if sum(1 for n in names if n.encode() in src) * 2 < len(names):
            continue
        for n in _walk(scan_js._parser(p).parse(src).root_node):
            if n.type != "object":
                continue
            mapping = {}
            for pair in n.children:
                if pair.type != "pair":
                    continue
                k, v = pair.child_by_field_name("key"), pair.child_by_field_name("value")
                key = scan_js._str(k) if k is not None and k.type == "string" else k.text.decode() if k is not None else None
                url = _url_value(v)
                if key in names and url:
                    mapping[key] = url
            if mapping:
                found.append(mapping)
    if not found:
        return {}
    top = max(len(m) for m in found)
    best = [m for m in found if len(m) == top]
    if top * 2 < len(names):
        return {}
    if any(m != best[0] for m in best):
        raise AmbiguousUrlMap(f"{len(best)} different object literals each map {top} of {len(names)} screen names to URLs")
    return best[0]
