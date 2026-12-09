"""Read JavaScript / TypeScript (React, Next, Node) with tree-sitter.

Imports are exact: `import {A} from "./a"` says which file is used, so no name matching.
Resolution handles relative paths, extension probing (`./x` -> x.ts, x.tsx, x/index.ts, ...),
tsconfig/jsconfig `paths` and `baseUrl` aliases, and barrel files (`export * from`, `export {a} from`)
by following the re-export to the file that really defines the name.

Type-only imports (`import type`, `import {type A}`, `export type {A} from`) make no edge: TypeScript erases
them. Known limit: an import without the `type` keyword that is only used as a type still counts."""
from __future__ import annotations

import json
import posixpath
import re
import subprocess
from collections import Counter
from pathlib import Path

import tree_sitter_javascript as tjs
import tree_sitter_typescript as tts
from tree_sitter import Language, Parser

from .fileinfo import FileInfo

EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
SKIP = {".git", "node_modules", ".next", "dist", "build", "out", "coverage", ".turbo", ".venv", "vendor"}
_JS, _TS, _TSX = (Parser(Language(x)) for x in (tjs.language(), tts.language_typescript(), tts.language_tsx()))

FUNC_NODES = {"function_declaration", "method_definition", "generator_function_declaration"}


def _parser(path: Path):
    return {".ts": _TS, ".tsx": _TSX}.get(path.suffix, _JS)


def _str(node) -> str | None:
    if node is None or node.type != "string":
        return None
    frag = next((c for c in node.children if c.type == "string_fragment"), None)
    return frag.text.decode() if frag is not None else ""


def _call_name(fn) -> str | None:
    if fn is None:
        return None
    if fn.type == "identifier":
        return fn.text.decode()
    if fn.type == "member_expression":
        p = fn.child_by_field_name("property")
        return p.text.decode() if p is not None else None
    return None


def _binding_names(node) -> list[str]:
    """Local names introduced by `const {a, b: c} = ...` / `const x = ...`."""
    out, stack = [], [node]
    while stack:
        n = stack.pop()
        if n.type in ("identifier", "shorthand_property_identifier_pattern"):
            out.append(n.text.decode())
        elif n.type == "pair_pattern":
            v = n.child_by_field_name("value")
            if v is not None:
                stack.append(v)
        else:
            stack.extend(n.children)
    return out


_PROP_ATTRS = {"aria-label", "accessibilityLabel", "title", "label", "placeholder", "alt"}
_TEST_ATTRS = {"testID", "data-testid"}
_I18N_FUNCS = {"msg", "t", "_"}
_I18N_MEMBERS = {("i18n", "_"), ("i18n", "t")}
_KEY_ELEMENTS = {"FormattedMessage": "id", "Trans": "i18nKey"}      # element -> attribute holding the literal key
_MAX_STRING = 120
_HOOK = re.compile(r"use[A-Z]")


def _jsx_element_name(name) -> str | None:
    """`Foo` -> Foo, `Layout.Screen` -> Layout (the identifier that is imported); host elements -> None."""
    if name is None:
        return None
    if name.type == "identifier":
        s = name.text.decode()
        return s if s[:1].isupper() else None
    if name.type == "member_expression":
        while name.type == "member_expression":
            name = name.child_by_field_name("object")
        return name.text.decode() if name is not None and name.type == "identifier" else None
    return None


def _template_text(node) -> str | None:
    """Text of a template string without substitutions; None if it has `${}`."""
    if any(c.type == "template_substitution" for c in node.children):
        return None
    return "".join(c.text.decode() for c in node.children if c.type == "string_fragment")


def _add_string(info: FileInfo, text: str | None, line: int, kind: str) -> None:
    text = " ".join((text or "").split())
    if text and len(text) <= _MAX_STRING:
        info.strings.append((text, line, kind))


def _jsx_attr(info: FileInfo, n) -> None:
    key = n.children[0] if n.children else None
    val = n.children[-1] if len(n.children) > 1 else None
    if key is None or val is None:
        return
    name = key.text.decode()
    kind = "prop" if name in _PROP_ATTRS else "test_id" if name in _TEST_ATTRS else None
    el = _jsx_element_name(n.parent.child_by_field_name("name")) if n.parent is not None else None
    if _KEY_ELEMENTS.get(el) == name:                       # <FormattedMessage id="k">, <Trans i18nKey="k">
        kind = "i18n"
    if kind is None:
        return
    if val.type == "jsx_expression":
        val = next((c for c in val.children if c.type in ("string", "template_string")), None)
    if val is None:
        return
    text = _str(val) if val.type == "string" else _template_text(val) if val.type == "template_string" else None
    _add_string(info, text, val.start_point[0] + 1, kind)


def _i18n_call(info: FileInfo, n) -> None:
    fn = n.child_by_field_name("function")
    args = n.child_by_field_name("arguments")
    if args is None or fn is None:
        return
    if fn.type == "identifier":
        ok = fn.text.decode() in _I18N_FUNCS
    elif fn.type == "member_expression":
        obj, prop = fn.child_by_field_name("object"), fn.child_by_field_name("property")
        ok = obj is not None and prop is not None and (obj.text.decode(), prop.text.decode()) in _I18N_MEMBERS
    else:
        ok = False
    if not ok:
        if _call_name(fn) == "formatMessage":                # formatMessage({id: 'k'}), intl.formatMessage({id: 'k'})
            obj = next((c for c in args.children if c.type == "object"), None)
            for pair in (obj.children if obj is not None else []):
                k = pair.child_by_field_name("key") if pair.type == "pair" else None
                v = pair.child_by_field_name("value") if pair.type == "pair" else None
                if k is not None and k.text == b"id" and v is not None and v.type == "string":
                    _add_string(info, _str(v), v.start_point[0] + 1, "i18n")
        return
    if args.type == "template_string":                       # msg`...` / t`...`
        _add_string(info, _template_text(args), args.start_point[0] + 1, "i18n")
        return
    first = next((c for c in args.children if c.type not in ("(", ")", ",", "comment")), None)
    if first is not None and first.type == "string":
        _add_string(info, _str(first), first.start_point[0] + 1, "i18n")


def scan_file(root: Path, path: Path) -> FileInfo:
    src = path.read_bytes()
    info = FileInfo(str(path.relative_to(root)), src.count(b"\n") + 1)
    stack = [_parser(path).parse(src).root_node]
    while stack:
        n = stack.pop()
        t = n.type
        if t in ("jsx_opening_element", "jsx_self_closing_element"):
            nm = _jsx_element_name(n.child_by_field_name("name"))
            if nm:
                info.renders_raw.append((nm, n.start_point[0] + 1))
        elif t == "jsx_text":
            raw = n.text.decode(errors="replace")
            lead = len(raw) - len(raw.lstrip())
            _add_string(info, raw, n.start_point[0] + 1 + raw[:lead].count("\n"), "jsx_text")
        elif t == "jsx_attribute":
            _jsx_attr(info, n)
        if t == "call_expression":
            _i18n_call(info, n)
        if t == "identifier" or t == "type_identifier":
            nm = n.text.decode()
            info.idents[nm] += 1
        elif t == "call_expression":
            fn = n.child_by_field_name("function")
            args = n.child_by_field_name("arguments")
            first = next((c for c in args.children if c.type == "string"), None) if args is not None else None
            if fn is not None and first is not None and (fn.type == "import" or (fn.type == "identifier" and fn.text == b"require")):
                spec = _str(first)
                par = n.parent
                local = _binding_names(par.child_by_field_name("name")) if par is not None and par.type == "variable_declarator" and par.child_by_field_name("name") is not None else []
                info.raw_imports.append((spec, [("*", x) for x in local]))
        elif t == "import_statement" and any(c.type == "type" for c in n.children):
            pass                                              # `import type ...`: erased at runtime
        elif t == "import_statement":
            spec = _str(n.child_by_field_name("source"))
            names = []
            for c in n.children:
                if c.type == "import_clause":
                    for d in c.children:
                        if d.type == "identifier":
                            names.append(("default", d.text.decode()))
                        elif d.type == "namespace_import":
                            names += [("*", x.text.decode()) for x in d.children if x.type == "identifier"]
                        elif d.type == "named_imports":
                            for s in d.children:
                                if s.type == "import_specifier" and not any(x.type == "type" for x in s.children):
                                    nm = s.child_by_field_name("name"); al = s.child_by_field_name("alias")
                                    names.append((nm.text.decode(), (al or nm).text.decode()))
            all_type = any(d.type == "named_imports" for c in n.children if c.type == "import_clause" for d in c.children) \
                and not names and not any(d.type in ("identifier", "namespace_import") for c in n.children if c.type == "import_clause" for d in c.children)
            if not all_type:
                info.raw_imports.append((spec, names))
        elif t == "export_statement":
            src_node = n.child_by_field_name("source")
            spec = _str(src_node)
            if spec is not None and any(c.type == "type" for c in n.children):
                pass                                          # `export type {A} from`
            elif spec is not None:
                clause = next((c for c in n.children if c.type == "export_clause"), None)
                if clause is None:
                    info.reexports.append((spec, "*", "*"))
                else:
                    for s in clause.children:
                        if s.type == "export_specifier" and not any(x.type == "type" for x in s.children):
                            nm = s.child_by_field_name("name"); al = s.child_by_field_name("alias")
                            info.reexports.append((spec, nm.text.decode(), (al or nm).text.decode()))
            else:
                decl = n.child_by_field_name("declaration")
                if decl is not None:
                    nm = decl.child_by_field_name("name")
                    if nm is not None:
                        info.exports.add(nm.text.decode())
                    elif decl.type in ("lexical_declaration", "variable_declaration"):
                        for d in decl.children:
                            if d.type == "variable_declarator":
                                info.exports.update(_binding_names(d.child_by_field_name("name")))
                else:
                    clause = next((c for c in n.children if c.type == "export_clause"), None)
                    if clause is not None:
                        for s in clause.children:
                            if s.type == "export_specifier":
                                nm = s.child_by_field_name("name"); al = s.child_by_field_name("alias")
                                info.exports.add((al or nm).text.decode())
                    if any(c.type == "default" for c in n.children):
                        info.exports.add("default")
        # functions: declarations, methods, and arrow/function expressions bound to a name
        name = None
        if t in FUNC_NODES:
            nm = n.child_by_field_name("name")
            name = nm.text.decode() if nm is not None else None
        elif t == "variable_declarator":
            v = n.child_by_field_name("value")
            if v is not None and v.type in ("arrow_function", "function_expression", "function"):
                nm = n.child_by_field_name("name")
                name = nm.text.decode() if nm is not None and nm.type == "identifier" else None
                n = v
        if name:
            info.methods.add(name)
        if t in ("class_declaration", "interface_declaration", "type_alias_declaration", "enum_declaration"):
            nm = n.child_by_field_name("name")
            if nm is not None:
                info.types.add(nm.text.decode())
        stack.extend(n.children)
    info.strings.sort(key=lambda x: x[1])
    info.renders_raw.sort(key=lambda x: x[1])
    return info


# ---------------------------------------------------------------- finding and resolving files
def _strip_json_comments(s: str) -> str:
    out, i, inside = [], 0, False
    while i < len(s):
        c = s[i]
        if inside:
            out.append(c)
            if c == "\\":
                out.append(s[i + 1]); i += 1
            elif c == '"':
                inside = False
        elif c == '"':
            inside = True; out.append(c)
        elif s.startswith("//", i):
            while i < len(s) and s[i] != "\n":
                i += 1
            continue
        elif s.startswith("/*", i):
            i = s.find("*/", i) + 2 or len(s)
            continue
        else:
            out.append(c)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def _read_ts_config(p: Path) -> dict:
    try:
        cfg = json.loads(_strip_json_comments(p.read_text(errors="replace")))
    except (ValueError, OSError):
        return {}
    opts = dict(cfg.get("compilerOptions") or {})
    ext = cfg.get("extends")
    if isinstance(ext, str) and ext.startswith("."):
        base = (p.parent / (ext if ext.endswith(".json") else ext + ".json"))
        if base.is_file():
            parent = _read_ts_config(base)
            if parent:
                opts = {**parent["opts"], **opts} if "opts" in parent else opts
                if "opts" in parent and "baseUrl" not in (cfg.get("compilerOptions") or {}) and "baseUrl" in parent["opts"]:
                    opts["baseUrl"] = posixpath.relpath(str((base.parent / parent["opts"]["baseUrl"]).resolve()), str(p.parent.resolve()))
    return {"opts": opts}


class Aliases(list):
    """The alias list of `aliases_for`, plus `packages` (the repo's own linked packages, name -> directory) and
    `mains` (directory -> the `main` field of its package.json)."""
    packages: dict = {}
    mains: dict = {}


def linked_packages(root: Path) -> dict[str, str]:
    """Packages of this repo that the root package.json depends on: `link:` and `file:` paths, and `workspace:` names
    (matched to the `name` of a package.json inside the repo). Only a directory inside the repo counts; the
    `node_modules` folder is never read. Returns {package name: repo-relative directory}."""
    root = Path(root)
    try:
        pkg = json.loads((root / "package.json").read_text())
    except (OSError, ValueError):
        return {}
    deps = {}
    for k in ("dependencies", "devDependencies", "peerDependencies"):
        deps.update(pkg.get(k) or {})
    names: dict[str, str] | None = None
    out = {}
    for name, spec in deps.items():
        if not isinstance(spec, str):
            continue
        kind, _, rest = spec.partition(":")
        if kind in ("link", "file") or (kind == "workspace" and rest.startswith(".")):
            d = posixpath.normpath(rest)
        elif kind == "workspace":
            if names is None:
                names = {}
                for p in sorted(root.rglob("package.json")):
                    rel = p.relative_to(root)
                    if SKIP & set(rel.parts[:-1]) or len(rel.parts) == 1:
                        continue
                    try:
                        n = json.loads(p.read_text()).get("name")
                    except (OSError, ValueError):
                        continue
                    if isinstance(n, str):
                        names.setdefault(n, rel.parent.as_posix())
            d = names.get(name)
        else:
            continue
        if d and d != "." and not d.startswith("..") and not posixpath.isabs(d) and (root / d).is_dir():
            out[name] = d
    return out


def workspace_packages(root: Path) -> tuple[dict[str, str], dict[str, dict]]:
    """Packages of a pnpm/npm workspace (a `pnpm-workspace.yaml`, or `workspaces` in the root package.json): every other
    package.json inside the repo with a `name`. Returns ({name: directory}, {directory: its `exports` map})."""
    root = Path(root)
    try:
        rootpkg = json.loads((root / "package.json").read_text())
    except (OSError, ValueError):
        rootpkg = {}
    if not ((root / "pnpm-workspace.yaml").is_file() or rootpkg.get("workspaces")):
        return {}, {}
    names, exports = {}, {}
    for p in sorted(root.rglob("package.json")):
        rel = p.relative_to(root)
        if SKIP & set(rel.parts[:-1]) or len(rel.parts) == 1:
            continue
        try:
            pj = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(pj.get("name"), str):
            names.setdefault(pj["name"], rel.parent.as_posix())
            if isinstance(pj.get("exports"), dict):
                exports[rel.parent.as_posix()] = pj["exports"]
    return names, exports


def _source_target(entry) -> str | None:
    """The file an `exports` entry points to through a condition whose name ends in `source` (a custom condition for
    unbuilt source, e.g. `@grafana-app/source`), else None: built files (`dist/`) are not read."""
    if isinstance(entry, dict):
        for k, v in entry.items():
            if k.split("/")[-1] == "source" or k == "source":
                return v if isinstance(v, str) else _source_target(v)
        for v in entry.values():
            hit = _source_target(v) if isinstance(v, dict) else None
            if hit:
                return hit
    return None


def aliases_for(root: Path) -> list[tuple[str, list[tuple[str, list[str]]], str | None]]:
    """[(directory, [(pattern, [target patterns relative to repo root])], baseUrl dir)] deepest first
    (an `Aliases` list, which also carries `.packages`)."""
    out = []
    for name in ("tsconfig.json", "jsconfig.json"):
        for p in root.rglob(name):
            rel = p.relative_to(root)
            if SKIP & set(rel.parts[:-1]):
                continue
            cfg = _read_ts_config(p)
            opts = cfg.get("opts", {})
            d = rel.parent.as_posix()
            d = "" if d == "." else d
            base = posixpath.normpath(posixpath.join(d, opts["baseUrl"])) if opts.get("baseUrl") else None
            if base == ".":
                base = ""
            pats = [(k, [posixpath.normpath(posixpath.join(base if base is not None else d, v)) for v in vs])
                    for k, vs in (opts.get("paths") or {}).items()]
            out.append((d, pats, base))
    res = Aliases(sorted(out, key=lambda x: -len(x[0])))
    res.packages = linked_packages(root)
    ws, res.exports = workspace_packages(root)
    for n, d in ws.items():
        res.packages.setdefault(n, d)
    res.mains = {}
    for d in res.packages.values():
        try:
            m = json.loads((Path(root) / d / "package.json").read_text()).get("main")
        except (OSError, ValueError):
            m = None
        if isinstance(m, str):
            res.mains[d] = m
    return res


PLATFORMS = ("web", "native", "ios", "android")
_PLATFORM_STEM = re.compile(r"^(?P<stem>.+)\.(?:%s)$" % "|".join(PLATFORMS))


def variant_key(path: str) -> tuple[str, bool]:
    """(directory/stem without a platform suffix, has a suffix): `a/List.web.tsx` -> (`a/List`, True)."""
    d, name = posixpath.split(path)
    stem = posixpath.splitext(name)[0]
    m = _PLATFORM_STEM.match(stem)
    return posixpath.join(d, m.group("stem") if m else stem), bool(m)


def _variants(base: str, known: set[str]) -> str | None:
    """The first platform variant of `base` (`base.web.tsx`, ...), in sort order."""
    hits = [f"{base}.{p}{e}" for p in PLATFORMS for e in EXTS if f"{base}.{p}{e}" in known]
    return min(hits) if hits else None


def _probe(base: str, known: set[str]) -> str | None:
    stem = re.sub(r"\.(m|c)?jsx?$", "", base) if re.search(r"\.(m|c)?jsx?$", base) else None
    bases = [base] + ([stem] if stem else [])
    for b in bases:
        if b in known:
            return b
        for e in EXTS:
            if b + e in known:
                return b + e
        for e in EXTS:
            if posixpath.join(b, "index" + e) in known:
                return posixpath.join(b, "index" + e)
    for b in bases:                                     # only platform variants exist: List.web.tsx, dir/index.native.tsx
        hit = _variants(b, known) or _variants(posixpath.join(b, "index"), known)
        if hit:
            return hit
    return None


def resolve(spec: str, from_path: str, known: set[str], aliases) -> str | None:
    if spec.startswith("."):
        return _probe(posixpath.normpath(posixpath.join(posixpath.dirname(from_path), spec)), known)
    for d, pats, base in aliases:
        if d and not from_path.startswith(d + "/"):
            continue
        for pat, targets in pats:
            star = pat.endswith("*")
            if (star and spec.startswith(pat[:-1])) or spec == pat:
                rest = spec[len(pat) - 1:] if star else ""
                for tg in targets:
                    hit = _probe(tg.replace("*", rest) if "*" in tg else tg, known)
                    if hit:
                        return hit
        if base is not None:
            hit = _probe(posixpath.normpath(posixpath.join(base, spec)), known)
            if hit:
                return hit
    for name, d in sorted(getattr(aliases, "packages", {}).items(), key=lambda kv: -len(kv[0])):
        if spec == name or spec.startswith(name + "/"):
            ex = getattr(aliases, "exports", {}).get(d)
            if ex:
                key = "." if spec == name else "./" + spec[len(name) + 1:]
                tgt = _source_target(ex.get(key))
                hit = tgt and _probe(posixpath.normpath(posixpath.join(d, tgt)), known)
                if hit:
                    return hit
        if spec == name:                            # the package's `main`, else its index
            main = getattr(aliases, "mains", {}).get(d)
            return (main and _probe(posixpath.join(d, main), known)) or _probe(d, known)
        if spec.startswith(name + "/"):
            return _probe(posixpath.join(d, spec[len(name) + 1:]), known)
    if spec.startswith("@/"):                       # the Next.js default when no tsconfig says otherwise
        for pre in ("src/", ""):
            hit = _probe(pre + spec[2:], known)
            if hit:
                return hit
    return None


def origin(by: dict, aliases, path: str, name: str, depth: int = 0) -> list[str]:
    """The file(s) that really define `name` when it is imported from `path`, following re-exports
    from barrel files. `by` maps repo path -> FileInfo."""
    f = by.get(path)
    if f is None:
        return []
    if name in f.exports or depth > 5:
        return [path]
    hits = []
    for spec, orig, as_ in f.reexports:
        if as_ == name or as_ == "*":
            tgt = resolve(spec, path, by.keys(), aliases)
            if tgt:
                hits += origin(by, aliases, tgt, orig if as_ == name and orig != "*" else name, depth + 1)
    return hits or [path]


def link(files: list[FileInfo], root: Path) -> None:
    """Fill `imports` (path -> weight) on every file."""
    known = {f.path for f in files}
    by = {f.path: f for f in files}
    aliases = aliases_for(root)

    def origin_(path: str, name: str) -> list[str]:
        return origin(by, aliases, path, name)

    for f in files:
        local_origin: dict[str, str] = {}               # local name -> repo file that defines it
        for spec, names in f.raw_imports:
            if not spec:
                continue
            tgt = resolve(spec, f.path, known, aliases)
            if tgt is None:
                continue
            if not names:
                f.imports[tgt] += 1
                continue
            for imported, local in names:
                uses = max(1, f.idents.get(local, 1))
                dests = origin_(tgt, imported) if imported not in ("*", "default") else [tgt]
                for dest in dests:
                    f.imports[dest] += uses
                if _HOOK.match(imported):
                    for dest in dests:
                        f.hooks[dest] += uses
                for dest in dests:
                    local_origin.setdefault(local, dest)
        for spec, _, _ in f.reexports:                  # a barrel depends on what it re-exports
            tgt = resolve(spec, f.path, known, aliases)
            if tgt and tgt != f.path:
                f.imports[tgt] += 1
        f.imports.pop(f.path, None)
        for name, line in f.renders_raw:                   # names defined here or in packages are dropped
            dest = local_origin.get(name)
            if dest and dest != f.path:
                f.renders[dest] += 1
                f.render_line.setdefault(dest, line)            # renders_raw is sorted by line


def candidates(root: Path, untracked: bool = False) -> list[Path]:
    pats = [f"*{e}" for e in EXTS]
    try:
        cmd = ["git", "-C", str(root), "ls-files", "-z", "--cached"] + (["--others", "--exclude-standard"] if untracked else [])
        out = subprocess.run(cmd + ["--"] + pats, capture_output=True, text=True, check=True).stdout
        return sorted({root / p for p in out.split("\0") if p and (root / p).is_file()})
    except (subprocess.CalledProcessError, FileNotFoundError):
        return sorted(p for e in EXTS for p in root.rglob(f"*{e}"))


def scan_repo(root: Path, exclude: list[str] | None = None, untracked: bool = False) -> list[FileInfo]:
    root = root.resolve()
    exclude = exclude or []
    files = []
    for p in candidates(root, untracked):
        rel = p.relative_to(root)
        if SKIP & set(rel.parts[:-1]) or rel.name.endswith(".d.ts") or any(rel.as_posix().startswith(e) for e in exclude):
            continue
        files.append(scan_file(root, p))
    link(files, root)
    return files
