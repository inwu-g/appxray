"""`appxray init` / `appxray config`: the files in `.appxray/` and the settings merged from them.

  detected.toml  what appxray found (framework, routes, features); rewritten on every `appxray init`
  config.toml    what the user decided; created once, never overwritten
  load(repo)     default < detected < config, each value with the source it came from"""
from __future__ import annotations

import json
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import catalog
from .datadir import data_dir

# Screens that are almost never product features. A match is shown on the map, with its pattern, and can be undone with
# `[entry_points] keep` (one glob) or `default_ignore = false` (all of them).
DEFAULT_IGNORE = ["/debug", "/debug/*", "/dev", "/dev/*", "/sys/*", "*Tester"]

DEFAULTS = {"framework": None, "rename": {}, "ignore": [], "extra_entry_points": [],
            "shell": [], "entry_ignore": [], "default_ignore": DEFAULT_IGNORE, "keep": [], "group": {}, "catalog": []}


# ---------------------------------------------------------------- TOML writer (no dependency)
def _scalar(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return json.dumps(str(v), ensure_ascii=False)


def _inline(v) -> str:
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_scalar(k)} = {_inline(x)}" for k, x in v.items()) + " }"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_inline(x) for x in v) + "]"
    return _scalar(v)


def dumps(data: dict) -> str:
    """Write a dict as TOML: scalars and lists first, then `[table]` sections, then `[[array of tables]]`."""
    lines: list[str] = []

    def emit(d: dict, prefix: str = "") -> None:
        for k, v in d.items():
            if not isinstance(v, dict) and not (isinstance(v, list) and v and all(isinstance(x, dict) for x in v)):
                lines.append(f"{_scalar(k)} = {_inline(v)}")
        for k, v in d.items():
            if isinstance(v, dict):
                lines.extend(["", f"[{prefix}{_scalar(k)}]"]); emit(v, f"{prefix}{_scalar(k)}.")
            elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                for item in v:
                    lines.extend(["", f"[[{prefix}{_scalar(k)}]]"]); emit(item, f"{prefix}{_scalar(k)}.")

    emit(data)
    return "\n".join(lines).lstrip("\n") + "\n"


# ---------------------------------------------------------------- settings
@dataclass
class Settings:
    values: dict = field(default_factory=lambda: {k: (v.copy() if hasattr(v, "copy") else v) for k, v in DEFAULTS.items()})
    sources: dict = field(default_factory=lambda: {k: "default" for k in DEFAULTS})

    def value(self, key):
        return self.values[key]

    def source(self, key) -> str:
        return self.sources[key]

    def set(self, key, value, source) -> None:
        self.values[key], self.sources[key] = value, source


def _read(path: Path) -> dict:
    return tomllib.loads(path.read_text()) if path.exists() else {}


def load(repo: Path, config: Path | None = None) -> Settings:
    """Settings of a repo. `config` replaces `<repo>/.appxray/config.toml` (same format)."""
    d = data_dir(Path(repo))
    detected, user = ({} if config else _read(d / "detected.toml")), _read(Path(config) if config else d / "config.toml")
    s = Settings()
    if detected.get("framework"):
        s.set("framework", detected["framework"], "detected")
    if user.get("framework"):
        s.set("framework", user["framework"], "user")
    cat = catalog.load(repo)                                            # the feature ontology, if the repo has one
    if cat:
        group, extra = catalog.as_settings(cat)
        s.set("catalog", cat, "catalog")
        if group:
            s.set("group", group, "catalog")
        if extra:
            s.set("extra_entry_points", extra, "catalog")
    feats = user.get("features", {})
    if feats.get("rename"):
        s.set("rename", dict(feats["rename"]), "user")
    if user.get("ignore", {}).get("paths"):
        s.set("ignore", list(user["ignore"]["paths"]), "user")
    if user.get("entry_points", {}).get("extra"):
        _merge(s, "extra_entry_points", list(user["entry_points"]["extra"]))
    if user.get("entry_points", {}).get("shell"):
        s.set("shell", list(user["entry_points"]["shell"]), "user")
    if user.get("entry_points", {}).get("ignore"):
        s.set("entry_ignore", list(user["entry_points"]["ignore"]), "user")
    if user.get("entry_points", {}).get("keep"):
        s.set("keep", list(user["entry_points"]["keep"]), "user")
    if user.get("entry_points", {}).get("default_ignore") is False:
        s.set("default_ignore", [], "user")
    if feats.get("group"):
        _merge(s, "group", dict(feats["group"]))
    return s


def _merge(s: Settings, key: str, user_value) -> None:
    """The user's config adds to (and, for the same key, overrides) what the catalog set."""
    if s.source(key) != "catalog":
        return s.set(key, user_value, "user")
    cur = s.value(key)
    merged = {**cur, **user_value} if isinstance(cur, dict) else cur + [x for x in user_value if x not in cur]
    s.set(key, merged, "catalog+user")


def show(repo: Path) -> str:
    s = load(repo)
    val = lambda k: [f.name for f in s.value(k)] if k == "catalog" else s.value(k)
    rows = [(k, val(k) if s.value(k) not in (None, [], {}) else ("(auto)" if k == "framework" else "(none)"), s.source(k))
            for k in DEFAULTS]
    return "\n".join(f"{k:20} {json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v}   [{src}]" for k, v, src in rows)


# ---------------------------------------------------------------- appxray init
def detected_data(det, fmap) -> dict:
    return {
        "framework": det.frameworks[0][0] if det.frameworks else "",
        "evidence": "; ".join(e for _, e in det.frameworks),
        "routes": [{"route": e.route, "file": e.file, **({} if e.file else {"unresolved": True}),
                    "declared_in": e.declared_in, "line": e.line} for e in det.entry_points],
        "features": [{"name": f.name, "entry_points": [e.route for e in f.entry_points], "files": len(f.files),
                      "sections": [{"name": n, "file": p} for n, p in f.sections]} for f in fmap.features],
    }


def _config_text(framework, rename, ignore) -> str:
    out = ["# Edit freely: `appxray init` never overwrites this file. See `appxray config <repo>` for the effective values.",
           f"framework = {_scalar(framework)}" if framework else '# framework = "react-navigation"', ""]
    out += ["[features]", f"rename = {_inline(rename)}", "",
            "[ignore]", f"paths = {_inline(ignore)}", "", "[entry_points]", "extra = []", ""]
    return "\n".join(out)


def _top_folders(paths, n=3) -> list[tuple[str, int]]:
    c = Counter("/".join(PurePosixPath(p).parts[:-1][:2]) or "." for p in paths)
    return c.most_common(n)


def _ask(prompt: str) -> str:
    return input(prompt).strip()


def init(root: Path, yes: bool = False, framework: str | None = None) -> int:
    from .features import load_map

    root = Path(root).resolve()
    cur = load(root)
    fw = framework or (cur.value("framework") if cur.source("framework") == "user" else None)
    ld = load_map(root, framework=fw)
    det, fmap = ld.det, ld.fmap

    fws = ", ".join(f"{n} ({e})" for n, e in det.frameworks) or "none detected"
    print(f"Framework: {fws}\nRoutes: {len(det.entry_points)}  ·  {len(fmap.features)} features ({fmap.grouping} grouping)  ·  "
          f"{len(det.unresolved)} unresolved routes  ·  {len(fmap.unreached)} unreached files")
    for i, f in enumerate(fmap.features, 1):
        print(f"  {i:>2}. {f.name}  ({len(f.entry_points)} screens, {len(f.files)} files)")
    for e in det.unresolved:
        print(f"  unresolved: {e.route}  (declared in {e.declared_in}:{e.line})")
    if fmap.unreached:
        print("Unreached files, top folders: " + ", ".join(f"{d} ({n})" for d, n in _top_folders(fmap.unreached)))

    rename, ignore = {}, []
    if not yes:
        renames = _ask("Rename features? `old=new; old=new`, old is a number or name (blank to skip): ")
        ignore = [p.strip() for p in _ask("Paths to ignore, comma-separated (blank to skip): ").split(",") if p.strip()]
        for part in filter(None, (p.strip() for p in renames.split(";"))):
            old, _, new = part.partition("=")
            old, new = old.strip(), new.strip()
            if old.isdigit() and 1 <= int(old) <= len(fmap.features):
                old = fmap.features[int(old) - 1].name
            if old and new:
                rename[old] = new

    d = data_dir(root)
    d.mkdir(exist_ok=True)
    (d / "detected.toml").write_text(dumps(detected_data(det, fmap)))
    cfg = d / "config.toml"
    if cfg.exists():
        print(f"{cfg} exists and was left unchanged; detected.toml was rewritten (diff it against your config to see what moved).")
        if rename or ignore:
            print("Answers not saved; add them to config.toml:\n" + _config_text(framework, rename, ignore))
    else:
        cfg.write_text(_config_text(framework, rename, ignore))
        print(f"Wrote {d / 'detected.toml'} and {cfg}")
    gi = d / ".gitignore"
    have = gi.read_text().split() if gi.exists() else []
    want = have + [x for x in ("out/", "cache/") if x not in have]
    if want != have:
        gi.write_text("\n".join(want) + "\n")
    return 0
