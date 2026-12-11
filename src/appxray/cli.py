"""appxray: map a React app into its features.

  appxray map <repo>       the feature graph as one offline HTML page (.appxray/out/map.html)
  appxray list <repo>      the same map as a plain list page (.appxray/out/features.html)
  appxray catalog <repo>   write a draft feature ontology from the current map (.appxray/catalog-info.draft.yaml)
  appxray check <repo>     check the feature ontology against the rules (exit code 1 when there is an error)
  appxray diff <repo> --base REF   how a change moves the feature map (.appxray/out/diff.html)
  appxray init <repo>      detect framework, routes and features; write .appxray/detected.yaml and config.yaml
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
    ap.add_argument("--config", type=Path, default=None, help="a YAML file in the .appxray/config.yaml format to use instead")
    ap.add_argument("--framework", default=None, help="skip detection: nextjs-app, nextjs-pages, expo-router, remix, "
                                                       "react-router, react-navigation")


def _load(a):
    from .catalog import CatalogError
    from .config import ConfigError
    from .features import load_map
    try:
        return load_map(a.repo, a.config, framework=a.framework)
    except (CatalogError, ConfigError) as e:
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


def _no_pages(a, ld) -> int:
    print(f"appxray: no pages found in {a.repo} (framework: {', '.join(n for n, _ in ld.det.frameworks) or 'none detected'}).")
    apps = _app_folders(Path(a.repo))
    if apps:
        print("This looks like a monorepo. Run appxray on the app's own folder:")
        for p in apps:
            print(f"  appxray map {Path(a.repo) / p}")
    else:
        print("Name the router with --framework, or list page files under `pages: extra:` in .appxray/config.yaml, "
              "or describe features in catalog-info.yaml.")
    return 1


def map_cmd(argv) -> int:
    from .web import export, render
    ap = argparse.ArgumentParser(prog="appxray map", description="Write the feature graph as one offline HTML page.")
    _common(ap)
    ap.add_argument("-o", "--out", type=Path, default=None, help="default: <repo>/.appxray/out/map.html")
    ap.add_argument("--json", type=Path, default=None, help="also write the data behind the page")
    ap.add_argument("--mermaid", type=Path, default=None, help="also write the feature graph as Mermaid (GitHub draws it)")
    ap.add_argument("--graphml", type=Path, default=None, help="also write the file graph as GraphML (Gephi, yEd, Cytoscape)")
    a = ap.parse_args(argv)
    t = time.time()
    ld = _load(a)
    if ld is None:
        return 2
    if not ld.det.route_entries:
        return _no_pages(a, ld)
    data = export(ld)
    out = _out(a.repo, a.out, "map.html")
    out.write_text(render(ld, data))
    if a.json:
        a.json.write_text(json.dumps(data, indent=1))
    if a.mermaid or a.graphml:
        from . import formats
        if a.mermaid:
            a.mermaid.write_text(formats.mermaid(data))
        if a.graphml:
            a.graphml.write_text(formats.graphml(ld, data))
    src = Counter(f["source"] for f in data["features"])
    fb = sum(1 for f in data["features"] if f["fallback"])
    print(f"{len(data['features'])} features from {data['start']['router']['pages']} router pages "
          f"({', '.join(data['start']['router']['frameworks']) or 'no router'}) in {time.time() - t:.0f} s")
    print("  " + " · ".join(f"{n} {s}" + (" (fallback)" if s in ("URL section", "page without URL", "similar pages") else "")
                            for s, n in src.most_common()))
    if fb:
        print(f"  {fb} of {len(data['features'])} features are fallback: name them in catalog-info.yaml (`appxray catalog` writes a draft)")
    if data["unresolved"]:
        u = data["unresolved"]
        print(f"  WARNING: {len(u)} route{'' if len(u) == 1 else 's'} could not be read; "
              f"{'its page is' if len(u) == 1 else 'their pages are'} missing from the map: "
              + ", ".join(e["route"] for e in u[:6]) + (", ..." if len(u) > 6 else "")
              + " (list them under `pages: extra:`)")
    lv = Counter(c["level"] for c in data["checks"])
    if lv["error"] or lv["warning"] or lv["suggestion"]:
        n = lambda k: f"{lv[k]} {k}{'' if lv[k] == 1 else 's'}"
        print(f"  checks: {n('error')}, {n('warning')}, {n('suggestion')} (`appxray check {a.repo}` lists them)")
    if data["ignored"]:
        n = len(data["ignored"])
        shown = ", ".join(f"{i['route']} ({', '.join(b['pattern'] for b in i['by'])})" for i in data["ignored"][:6])
        print(f"  {n} page{'' if n == 1 else 's'} ignored: {shown}{', ...' if n > 6 else ''}")
        if any(b["source"] == "default" for i in data["ignored"] for b in i["by"]):
            print("  to bring one back: add the route under `pages: keep:` in .appxray/config.yaml")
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
    out.write_text(draft(ld.fmap, ld.settings.value("catalog")))
    print(f"{len(ld.fmap.features)} features written as a draft. Review it, then save it as catalog-info.yaml in the repo root.")
    print(out)
    return 0


def init_cmd(argv) -> int:
    from . import config as CF
    ap = argparse.ArgumentParser(prog="appxray init", description="Detect framework, routes and features; write .appxray/detected.yaml and config.yaml.")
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


def check_cmd(argv) -> int:
    from .check import run, text
    ap = argparse.ArgumentParser(prog="appxray check", description="Check the feature ontology against the rules.")
    _common(ap)
    a = ap.parse_args(argv)
    ld = _load(a)
    if ld is None:
        return 2
    found = run(ld)
    print(text(found))
    return 1 if any(f.level == "error" for f in found) else 0


def diff_cmd(argv) -> int:
    from . import diff as DF
    from .web import render
    ap = argparse.ArgumentParser(prog="appxray diff", description="How a change moves the feature map: the map at --base "
                                 "against the working tree (or --head), as a summary and a map page with the changes marked.")
    _common(ap)
    ap.add_argument("--base", required=True, help="git ref to compare against, e.g. main or HEAD~1")
    ap.add_argument("--head", default=None, help="git ref for the new side (default: the working tree)")
    ap.add_argument("--markdown", action="store_true", help="print the summary as Markdown (for a pull request comment)")
    ap.add_argument("-o", "--out", type=Path, default=None, help="default: <repo>/.appxray/out/diff.html")
    a = ap.parse_args(argv)
    from .catalog import CatalogError
    from .config import ConfigError
    import subprocess as sp
    try:
        base = DF.map_at(a.repo, a.base, a.config, a.framework)
        head = DF.map_at(a.repo, a.head, a.config, a.framework)
    except sp.CalledProcessError as e:
        print(f"appxray: git failed: {(e.stderr or '').strip() or e}", file=sys.stderr)
        return 2
    d = DF.compare(base.data, head.data)
    side = lambda s: {"ref": s.ref, "commit": s.commit}
    data = {**head.data, "diff": {**d, "base": side(base), "head": side(head)}}
    out = _out(a.repo, a.out, "diff.html")
    out.write_text(render(head.loaded, data))
    print(DF.text(d, base, head, markdown=a.markdown))
    print(out, file=sys.stderr if a.markdown else sys.stdout)
    return 0


COMMANDS = {"map": map_cmd, "list": list_cmd, "catalog": catalog_cmd, "check": check_cmd, "diff": diff_cmd,
            "init": init_cmd, "config": config_cmd}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help") or argv[0] not in COMMANDS:
        print(__doc__)
        return 0 if not argv or argv[0] in ("-h", "--help") else 2
    from .catalog import CatalogError
    from .config import ConfigError
    try:
        return COMMANDS[argv[0]](argv[1:])
    except (CatalogError, ConfigError) as e:      # init / config / check read the same files
        print(f"appxray: {e}", file=sys.stderr)
        return 2
