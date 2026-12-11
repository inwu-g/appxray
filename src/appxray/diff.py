"""`appxray diff`: how a change moves the feature map, between two git refs (or a ref and the working tree).

Both sides are mapped the same way: the base in a temporary `git worktree` at that ref, with the config and ontology
committed there; the head in the working tree (or its own worktree when `--head` is given). Features are matched by
name. Because the map is the same on every run, every difference comes from the change.

  feature status   added / removed / changed / same
  pages            page files added to or removed from the feature
  files            files the feature started using (and at most 2 other features use after the change) or stopped
                   using (and at most 2 others used before). A file that becomes shared core is not counted for
                   every feature; it is listed once under "became shared core".
  moved files      files whose set of features changed, with the before and after sets; files that are shared core
                   on both sides are left out"""
from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

FEW_MAX = 3


@dataclass
class Side:
    ref: str            # what the user asked for ("main", "HEAD~1", "working tree")
    commit: str         # short sha, "" for the working tree
    data: dict          # web.export() of that side
    loaded: object      # features.Loaded, for rendering the head side


def _git(cwd, *args) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def map_at(app: Path, ref: str | None, config=None, framework=None) -> Side:
    """Map `app` at `ref` (None = the working tree as it is)."""
    from .features import load_map
    from .web import export
    app = Path(app).resolve()
    if ref is None:
        ld = load_map(app, config, framework=framework)
        return Side("working tree", "", export(ld), ld)
    top = Path(_git(app, "rev-parse", "--show-toplevel")).resolve()
    commit = _git(top, "rev-parse", "--short", f"{ref}^{{commit}}")
    tmp = Path(tempfile.mkdtemp(prefix="appxray-"))
    wt = tmp / top.name                                  # keep the repo's folder name
    _git(top, "worktree", "add", "--detach", "--quiet", str(wt), commit)
    try:
        ld = load_map(wt / app.relative_to(top), config, framework=framework)
        data = export(ld)
    finally:
        subprocess.run(["git", "-C", str(top), "worktree", "remove", "--force", str(wt)], capture_output=True)
        subprocess.run(["git", "-C", str(top), "worktree", "prune"], capture_output=True)
    return Side(ref, commit, data, ld)


def compare(base: dict, head: dict) -> dict:
    """The diff between two exported maps, in the form the page and the text report use."""
    ub, uh = base["used_by"], head["used_by"]
    moved = []
    for p in sorted(set(ub) | set(uh)):
        b, h = ub.get(p, []), uh.get(p, [])
        if b == h or (len(b) > FEW_MAX and len(h) > FEW_MAX):
            continue
        moved.append({"file": p, "before": b, "after": h})
    pages = lambda d: {f["name"]: sorted(s["file"] for s in f["pages"]) for f in d["features"]}
    pb, ph = pages(base), pages(head)
    feats = {}
    for name in sorted(set(pb) | set(ph)):
        plus = [m["file"] for m in moved if name in m["after"] and name not in m["before"] and len(m["after"]) <= FEW_MAX]
        minus = [m["file"] for m in moved if name in m["before"] and name not in m["after"] and len(m["before"]) <= FEW_MAX]
        pa, pr = sorted(set(ph.get(name, [])) - set(pb.get(name, []))), sorted(set(pb.get(name, [])) - set(ph.get(name, [])))
        status = ("added" if name not in pb else "removed" if name not in ph
                  else "changed" if plus or minus or pa or pr else "same")
        feats[name] = {"status": status, "pages_added": pa, "pages_removed": pr, "files_added": plus, "files_removed": minus}
    core = [m["file"] for m in moved if len(m["after"]) > FEW_MAX]
    return {"features": feats, "moved": moved, "became_core": core}


def text(d: dict, base: Side, head: Side, markdown: bool = False) -> str:
    F = d["features"]
    by = {s: [n for n, f in F.items() if f["status"] == s] for s in ("added", "removed", "changed", "same")}
    label = lambda s: f"{s.ref} ({s.commit})" if s.commit and s.commit != s.ref else s.ref
    head_line = f"appxray diff: {label(base)} → {label(head)}"
    nf = len(by["added"])
    summary = (f"{nf} feature{'' if nf == 1 else 's'} added, {len(by['removed'])} removed, {len(by['changed'])} changed, "
               f"{len(by['same'])} unchanged; {len(d['moved'])} file{'' if len(d['moved']) == 1 else 's'} changed feature"
               + (f", {len(d['became_core'])} of them became shared core" if d["became_core"] else ""))
    rows = []
    for s, mark in (("added", "+"), ("removed", "−"), ("changed", "~")):
        for n in by[s]:
            f = F[n]
            bits = []
            if f["pages_added"]:
                bits.append(f"+{len(f['pages_added'])} page{'s' * (len(f['pages_added']) != 1)} ({', '.join(f['pages_added'])})")
            if f["pages_removed"]:
                bits.append(f"−{len(f['pages_removed'])} page{'s' * (len(f['pages_removed']) != 1)} ({', '.join(f['pages_removed'])})")
            if f["files_added"] or f["files_removed"]:
                bits.append(f"files +{len(f['files_added'])} −{len(f['files_removed'])}")
            rows.append((mark, n, s, "; ".join(bits)))
    if not markdown:
        out = [head_line, summary]
        out += [f"  {m} {n}  {b}" for m, n, _, b in rows]
        if d["moved"]:
            out.append(f"files that changed feature ({len(d['moved'])}):")
            out += [f"  {m['file']}  {_set(m['before'])} → {_set(m['after'])}" for m in d["moved"][:40]]
            if len(d["moved"]) > 40:
                out.append(f"  ... and {len(d['moved']) - 40} more")
        return "\n".join(out)
    out = [f"### {head_line}", "", summary, ""]
    if rows:
        out += ["| | Feature | Change |", "|---|---|---|"] + [f"| {m} | **{n}** ({s}) | {b or '—'} |" for m, n, s, b in rows] + [""]
    if d["moved"]:
        out += ["<details><summary>Files that changed feature</summary>", "", "| File | Before | After |", "|---|---|---|"]
        out += [f"| `{m['file']}` | {_set(m['before'])} | {_set(m['after'])} |" for m in d["moved"]]
        out += ["", "</details>"]
    return "\n".join(out)


def _set(names: list) -> str:
    if not names:
        return "(none)"
    return "shared core" if len(names) > FEW_MAX else ", ".join(names)
