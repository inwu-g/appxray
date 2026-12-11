"""`appxray init` / `appxray config`: the files in `.appxray/` and the settings merged from them.

  detected.yaml  what appxray found (framework, routes, features); rewritten on every `appxray init`
  config.yaml    what the user decided; created once, never overwritten
  load(repo)     default < detected < config, each value with the source it came from"""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import yaml

from . import catalog
from .datadir import data_dir

# Pages that are almost never product features. A match is shown on the map, with its pattern, and can be undone with
# `pages: keep:` (one glob) or `default_ignore: false` (all of them).
DEFAULT_IGNORE = ["/debug", "/debug/*", "/dev", "/dev/*", "/sys/*", "*Tester", "*NotFound", "/404", "/not-found"]

# Every key config.yaml may hold; anything else is an error, so a typo is never silently ignored.
KNOWN = {"framework": (), "shell": (), "features": ("rename", "group", "paths"), "pages": ("extra", "ignore", "keep", "default_ignore"),
         "ignore": ("paths",)}

DEFAULTS = {"framework": None, "rename": {}, "ignore": [], "extra_pages": [],
            "shell": [], "entry_ignore": [], "default_ignore": DEFAULT_IGNORE, "keep": [], "group": {}, "anchors": {}, "catalog": []}


class ConfigError(ValueError):
    """A config file that cannot be used; the message names the file."""


def dumps(data: dict) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False, width=120)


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
    if not path.exists():
        if path.name == "config.yaml" and path.with_name("config.toml").exists():
            raise ConfigError(f"{path.with_name('config.toml')}: appxray now reads {path.name} (YAML; the README lists the settings); "
                              "convert the file and rename it")
        return {}
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        raise ConfigError(f"{path}: not valid YAML ({e.__class__.__name__})") from e
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected settings (key: value), got a {type(data).__name__}")
    return data


def _list(v, where: str) -> list:
    """A list setting; one string is read as a list of one (`extra: src/Login.tsx`)."""
    if isinstance(v, str):
        return [v]
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ConfigError(f"{where}: expected a list of strings")
    return list(v)


def _dict(v, where: str) -> dict:
    if not isinstance(v, dict) or not all(isinstance(k, str) and isinstance(x, str) for k, x in v.items()):
        raise ConfigError(f"{where}: expected `\"old\": \"new\"` pairs")
    return dict(v)


def _section(user: dict, key: str, path) -> dict:
    v = user.get(key) or {}
    if not isinstance(v, dict):
        raise ConfigError(f"{path}: `{key}` should hold settings (key: value)")
    return v


def load(repo: Path, config: Path | None = None) -> Settings:
    """Settings of a repo. `config` replaces `<repo>/.appxray/config.yaml` (same format)."""
    d = data_dir(Path(repo))
    cfg_path = Path(config) if config else d / "config.yaml"
    detected, user = ({} if config else _read(d / "detected.yaml")), _read(cfg_path)
    s = Settings()
    if detected.get("framework"):
        s.set("framework", detected["framework"], "detected")
    if user.get("framework"):
        s.set("framework", str(user["framework"]), "user")
    cat = catalog.load(repo)                                            # the feature ontology, if the repo has one
    if cat:
        group, extra = catalog.as_settings(cat)
        s.set("catalog", cat, "catalog")
        if group:
            s.set("group", group, "catalog")
        if extra:
            s.set("extra_pages", extra, "catalog")
        if catalog.anchors(cat):
            s.set("anchors", catalog.anchors(cat), "catalog")
    if "entry_points" in user:
        raise ConfigError(f"{cfg_path}: `entry_points` is now `pages` (extra, ignore, keep, default_ignore); `shell` moved to the top level")
    feats, ign, ep = (_section(user, k, cfg_path) for k in ("features", "ignore", "pages"))
    for where, got, allowed in (("", user, KNOWN), ("features.", feats, KNOWN["features"]), ("pages.", ep, KNOWN["pages"]),
                                ("ignore.", ign, KNOWN["ignore"])):
        unknown = sorted(set(got) - set(allowed))
        if unknown:
            raise ConfigError(f"{cfg_path}: unknown setting {', '.join(where + str(k) for k in unknown)} "
                              f"(known: {', '.join(where + k for k in allowed)})")
    if feats.get("rename"):
        s.set("rename", _dict(feats["rename"], f"{cfg_path}: features.rename"), "user")
    if ign.get("paths"):
        s.set("ignore", _list(ign["paths"], f"{cfg_path}: ignore.paths"), "user")
    if ep.get("extra"):
        _merge(s, "extra_pages", _list(ep["extra"], f"{cfg_path}: pages.extra"))
    if user.get("shell"):
        s.set("shell", _list(user["shell"], f"{cfg_path}: shell"), "user")
    if ep.get("ignore"):
        s.set("entry_ignore", _list(ep["ignore"], f"{cfg_path}: pages.ignore"), "user")
    if ep.get("keep"):
        s.set("keep", _list(ep["keep"], f"{cfg_path}: pages.keep"), "user")
    if "default_ignore" in ep and ep["default_ignore"] not in (True, False):
        raise ConfigError(f"{cfg_path}: pages.default_ignore should be true or false")
    if ep.get("default_ignore") is False:
        s.set("default_ignore", [], "user")
    if feats.get("group"):
        _merge(s, "group", _dict(feats["group"], f"{cfg_path}: features.group"))
    if feats.get("paths"):
        _merge(s, "anchors", _dict(feats["paths"], f"{cfg_path}: features.paths"))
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
                    "declared_in": e.declared_in, "line": e.line} for e in det.route_entries],
        "features": [{"name": f.name, "routes": [e.route for e in f.route_entries], "files": len(f.files),
                      "sections": [{"name": n, "file": p} for n, p in f.sections]} for f in fmap.features],
    }


def _config_text(framework, rename, ignore) -> str:
    """The first config.yaml: the answers given, plus every other setting commented out with an example."""
    fw = f"framework: {json.dumps(framework)}" if framework else "# framework: react-navigation        # skip detection"
    ren = "\n".join(f"    {json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}" for k, v in rename.items())
    paths = "\n".join(f"    - {json.dumps(p, ensure_ascii=False)}" for p in ignore)
    return f"""# Edit freely: `appxray init` never overwrites this file. `appxray config <repo>` shows the effective values.
# Quote globs: in YAML a value that starts with * must be in quotes ("*Tester").
{fw}

features:
  rename:{"" if rename else " {}"}{chr(10) + ren if rename else "                          # settings: Account"}
  # group:                              # move pages (route or URL glob) into a feature
  #   "/help/*": Support
  # paths:                              # anchors: files under a folder belong to a feature, however many pages use them
  #   src/telemetry/: Telemetry

pages:
  extra: []                             # pages the router does not list (a modal, a sheet), e.g. src/LoginModal.tsx
  # ignore: ["/old/*"]                  # more routes that are not features (adds to the default list)
  # keep: ["/dev/*"]                    # undo a default ignore for these routes
  # default_ignore: false               # turn the default list off

# shell: [src/App.tsx]                  # files that start the app (default: detected)

ignore:
  paths:{"" if ignore else " []"}{chr(10) + paths if ignore else "                            # never read these, e.g. src/generated/"}
"""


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
    print(f"Framework: {fws}\nRoutes: {len(det.route_entries)}  ·  {len(fmap.features)} features ({fmap.grouping} grouping)  ·  "
          f"{len(det.unresolved)} unresolved routes  ·  {len(fmap.unreached)} unreached files")
    for i, f in enumerate(fmap.features, 1):
        print(f"  {i:>2}. {f.name}  ({len(f.route_entries)} routes, {len(f.files)} files)")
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
    (d / "detected.yaml").write_text("# Written by `appxray init`; rewritten every time. Your settings go in config.yaml.\n"
                                      + dumps(detected_data(det, fmap)))
    cfg = d / "config.yaml"
    if cfg.exists():
        print(f"{cfg} exists and was left unchanged; detected.yaml was rewritten (diff it against your config to see what moved).")
        if rename or ignore:
            print("Answers not saved; add them to config.yaml:\n" + _config_text(framework, rename, ignore))
    else:
        cfg.write_text(_config_text(framework, rename, ignore))
        print(f"Wrote {d / 'detected.yaml'} and {cfg}")
    gi = d / ".gitignore"
    have = gi.read_text().split() if gi.exists() else []
    want = have + [x for x in ("out/", "cache/") if x not in have]
    if want != have:
        gi.write_text("\n".join(want) + "\n")
    return 0
