"""The repo's own linked packages resolve by name and subpath; every other bare import stays external."""
import json
import subprocess

from appxray.scan_js import aliases_for, linked_packages, resolve, scan_repo


def make(tmp_path, files, deps=None):
    files = dict(files)
    if deps is not None:
        files["package.json"] = json.dumps({"name": "app", "dependencies": deps})
    for p, s in files.items():
        f = tmp_path / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(s)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path)
    return scan_repo(tmp_path)


FILES = {
    "modules/ui/package.json": json.dumps({"name": "@org/ui", "main": "index.ts"}),
    "modules/ui/index.ts": "export const Btn = 1",
    "modules/ui/src/Deep.ts": "export const Deep = 2",
    "modules/lib/package.json": json.dumps({"name": "lib", "main": "src/entry"}),
    "modules/lib/src/entry.ts": "export const lib = 3",
    "modules/noname/index.ts": "export const noname = 4",
    "src/a.ts": "import {Btn} from '@org/ui'\nimport {Deep} from '@org/ui/src/Deep'\nimport {lib} from 'lib'\n"
                "import {noname} from 'noname'\nimport {x} from 'outside'\nimport React from 'react'\n"
                "export const a = [Btn, Deep, lib, noname, x, React]",
    "node_modules/react/index.js": "module.exports = 1",
}
DEPS = {"@org/ui": "link:./modules/ui", "lib": "workspace:*", "noname": "file:./modules/noname",
        "outside": "link:../elsewhere", "react": "^18.0.0"}


def test_name_and_subpath_resolve(tmp_path):
    fs = make(tmp_path, FILES, DEPS)
    known = {f.path for f in fs}
    pk = linked_packages(tmp_path)
    assert pk == {"@org/ui": "modules/ui", "lib": "modules/lib", "noname": "modules/noname"}     # precondition
    al = aliases_for(tmp_path)
    assert resolve("@org/ui", "src/a.ts", known, al) == "modules/ui/index.ts"                    # main
    assert resolve("@org/ui/src/Deep", "src/a.ts", known, al) == "modules/ui/src/Deep.ts"        # subpath
    assert resolve("lib", "src/a.ts", known, al) == "modules/lib/src/entry.ts"                    # workspace: by package.json name; main without extension
    assert resolve("noname", "src/a.ts", known, al) == "modules/noname/index.ts"                  # no main: index
    a = next(f for f in fs if f.path == "src/a.ts")
    assert {"modules/ui/index.ts", "modules/ui/src/Deep.ts", "modules/lib/src/entry.ts", "modules/noname/index.ts"} <= set(a.imports)


def test_outside_package_and_normal_npm_names_stay_external(tmp_path):
    fs = make(tmp_path, FILES, DEPS)
    known = {f.path for f in fs}
    assert "node_modules/react/index.js" not in known                                              # precondition: never scanned
    al = aliases_for(tmp_path)
    assert resolve("outside", "src/a.ts", known, al) is None                                       # points outside the repo
    assert resolve("react", "src/a.ts", known, al) is None
    a = next(f for f in fs if f.path == "src/a.ts")
    assert not any(p.startswith("node_modules") or "outside" in p for p in a.imports)              # no edge out of the repo


def test_a_dependency_that_is_not_listed_is_not_resolved_and_only_the_root_package_json_counts(tmp_path):
    files = dict(FILES)
    files["modules/ui/package.json"] = json.dumps({"name": "@org/ui", "main": "index.ts",
                                                    "dependencies": {"hidden": "link:../noname"}})
    fs = make(tmp_path, files, {"@org/ui": "link:./modules/ui"})
    assert linked_packages(tmp_path) == {"@org/ui": "modules/ui"}                                  # nested package.json is not read for links
    assert resolve("hidden", "src/a.ts", {f.path for f in fs}, aliases_for(tmp_path)) is None


def test_workspace_package_resolves_through_its_source_export_condition(tmp_path):
    """A pnpm/npm workspace package that nobody lists as a dependency of the root resolves by name; its `exports` map
    is read, and a condition named `...source` (Grafana's `@grafana-app/source`) wins over `import`/`main` (built files)."""
    files = {
        "pnpm-workspace.yaml": "packages:\n  - packages/*\n",
        "package.json": json.dumps({"name": "root", "private": True}),
        "packages/ui/package.json": json.dumps({"name": "@org/ui", "main": "./dist/cjs/index.cjs", "exports": {
            ".": {"@org/source": "./src/index.ts", "import": "./dist/esm/index.mjs"},
            "./unstable": {"@org/source": "./src/unstable.ts", "import": "./dist/esm/unstable.mjs"}}}),
        "packages/ui/src/index.ts": "export const Btn = 1",
        "packages/ui/src/unstable.ts": "export const Beta = 2",
        "packages/plain/package.json": json.dumps({"name": "plain", "main": "lib.ts"}),
        "packages/plain/lib.ts": "export const plain = 3",
        "src/a.ts": "import {Btn} from '@org/ui'\nimport {Beta} from '@org/ui/unstable'\nimport {plain} from 'plain'\n"
                    "export const a = [Btn, Beta, plain]",
    }
    fs = make(tmp_path, files)
    known = {f.path for f in fs}
    al = aliases_for(tmp_path)
    assert resolve("@org/ui", "src/a.ts", known, al) == "packages/ui/src/index.ts"
    assert resolve("@org/ui/unstable", "src/a.ts", known, al) == "packages/ui/src/unstable.ts"
    assert resolve("plain", "src/a.ts", known, al) == "packages/plain/lib.ts"
    a = next(f for f in fs if f.path == "src/a.ts")
    assert {"packages/ui/src/index.ts", "packages/ui/src/unstable.ts", "packages/plain/lib.ts"} <= set(a.imports)
