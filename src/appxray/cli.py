"""appxray: map a React app into its features.

  appxray map <repo>       the feature graph as one offline HTML page (.appxray/out/map.html)
  appxray list <repo>      the same map as a plain list page (.appxray/out/features.html)
  appxray catalog <repo>   write a draft feature ontology from the current map (.appxray/catalog-info.draft.yaml)
  appxray init <repo>      detect framework, routes and features; write .appxray/detected.toml and config.toml
  appxray config <repo>    show every setting and where its value comes from"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

from .datadir import data_dir


def _out(repo: Path, given: Path | None, name: str) -> Path:
    out = given or data_dir(repo) / "out" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    gi = data_dir(repo) / ".gitignore"
    if not given and not gi.exists():
        gi.write_text("out/\n")
    return out


def _common(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("repo", type=Path, help="the app's folder (in a monorepo, the app's own folder, e.g. apps/web)")
    ap.add_argument("--config", type=Path, default=None, help="a TOML file in the .appxray/config.toml format to use instead")
    ap.add_argument("--framework", default=None, help="skip detection: nextjs-app, nextjs-pages, expo-router, remix, "
                                                       "react-router, react-navigation")


def _load(a):
    from .catalog import CatalogError
    from .features import load_map
    try:
        return load_map(a.repo, a.config, framework=a.framework)
    except CatalogError as e:
        print(f"appxray: {e}", file=sys.stderr)
        return None


def _app_folders(root: Path) -> list[str]:
    """Folders below the root (up to 3 levels, skipping node_modules) whose package.json names a router appxray knows."""
    from .adapters import detect
    out = []
    for pj in sorted(root.glob("*/package.json")) + sorted(root.glob("*/*/package.json")) + sorted(root.glob("*/*/*/package.json")):
        if "node_modules" in pj.parts:
            continue
        if any(n != "manual" for n, _ in detect(pj.parent)):
            out.append(pj.parent.relative_to(root).as_posix())
    return out


def _no_screens(a, ld) -> int:
    print(f"appxray: no screens found in {a.repo} (framework: {', '.join(n for n, _ in ld.det.frameworks) or 'none detected'}).")
    apps = _app_folders(Path(a.repo))
    if apps:
        print("This looks like a monorepo. Run appxray on the app's own folder:")
        for p in apps:
            print(f"  appxray map {Path(a.repo) / p}")
    else:
        print("Name the router with --framework, or list screen files under [entry_points] extra in .appxray/config.toml, "
              "or describe features in catalog-info.yaml.")
    return 1


def map_cmd(argv) -> int:
    from .web import export, render
    ap = argparse.ArgumentParser(prog="appxray map", description="Write the feature graph as one offline HTML page.")
    _common(ap)
    ap.add_argument("-o", "--out", type=Path, default=None, help="default: <repo>/.appxray/out/map.html")
    ap.add_argument("--json", type=Path, default=None, help="also write the data behind the page")
    a = ap.parse_args(argv)
    t = time.time()
    ld = _load(a)
    if ld is None:
        return 2
    if not ld.det.entry_points:
        return _no_screens(a, ld)
    data = export(ld)
    out = _out(a.repo, a.out, "map.html")
    out.write_text(render(ld, data))
    if a.json:
        a.json.write_text(json.dumps(data, indent=1))
    src = Counter(f["source"] for f in data["features"])
    fb = sum(1 for f in data["features"] if f["fallback"])
    print(f"{len(data['features'])} features from {data['start']['router']['screens']} router screens "
          f"({', '.join(data['start']['router']['frameworks']) or 'no router'}) in {time.time() - t:.0f} s")
    print("  " + " · ".join(f"{n} {s}" + (" (fallback)" if s in ("URL section", "screen without URL", "similar screens") else "")
                            for s, n in src.most_common()))
    if fb:
        print(f"  {fb} of {len(data['features'])} features are fallback: name them in catalog-info.yaml (`appxray catalog` writes a draft)")
    if data["start"]["ontology"]["unmatched"]:
        print(f"  catalog features that matched no screen: {', '.join(data['start']['ontology']['unmatched'])}")
    if data["ignored"]:
        n = len(data["ignored"])
        shown = ", ".join(f"{i['route']} ({', '.join(b['pattern'] for b in i['by'])})" for i in data["ignored"][:6])
        print(f"  {n} screen{'' if n == 1 else 's'} ignored: {shown}{', ...' if n > 6 else ''}")
        if any(b["source"] == "default" for i in data["ignored"] for b in i["by"]):
            print("  to bring one back: [entry_points] keep = [\"<route>\"] in .appxray/config.toml")
    print(f"  cluster check: {len(data['check']['flags'])} files to review")
    print(out)
    return 0


def list_cmd(argv) -> int:
    from .feature_page import render
    ap = argparse.ArgumentParser(prog="appxray list", description="Write the feature map as a plain list page.")
    _common(ap)
    ap.add_argument("-o", "--out", type=Path, default=None, help="default: <repo>/.appxray/out/features.html")
    a = ap.parse_args(argv)
    ld = _load(a)
    if ld is None:
        return 2
    out = _out(a.repo, a.out, "features.html")
    out.write_text(render(ld))
    print(out)
    return 0


def catalog_cmd(argv) -> int:
    from .catalog import DRAFT, draft
    ap = argparse.ArgumentParser(prog="appxray catalog", description="Write a draft feature ontology from the current map.")
    _common(ap)
    a = ap.parse_args(argv)
    ld = _load(a)
    if ld is None:
        return 2
    out = Path(a.repo) / DRAFT
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(draft(ld.fmap))
    print(f"{len(ld.fmap.features)} features written as a draft. Review it, then save it as catalog-info.yaml in the repo root.")
    print(out)
    return 0


def init_cmd(argv) -> int:
    from . import config as CF
    ap = argparse.ArgumentParser(prog="appxray init", description="Detect framework, routes and features; write .appxray/detected.toml and config.toml.")
    ap.add_argument("repo", type=Path)
    ap.add_argument("--yes", "-y", action="store_true", help="don't ask questions; write defaults")
    ap.add_argument("--framework", default=None, help="skip detection and use this framework")
    a = ap.parse_args(argv)
    return CF.init(a.repo, a.yes, a.framework)


def config_cmd(argv) -> int:
    from . import config as CF
    ap = argparse.ArgumentParser(prog="appxray config", description="Show every setting and where its value comes from.")
    ap.add_argument("repo", type=Path)
    print(CF.show(ap.parse_args(argv).repo))
    return 0


COMMANDS = {"map": map_cmd, "list": list_cmd, "catalog": catalog_cmd, "init": init_cmd, "config": config_cmd}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help") or argv[0] not in COMMANDS:
        print(__doc__)
        return 0 if not argv or argv[0] in ("-h", "--help") else 2
    return COMMANDS[argv[0]](argv[1:])
