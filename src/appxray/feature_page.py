"""`appxray features`: the feature map as one self-contained HTML page (no network; every text is escaped).

feature -> screens -> sections -> files, then separate lists for the files used by a few features (with their names),
by 4 or more (app-wide), the shell, the files only ignored screens use and the files nobody reaches. Each block starts with one line that
says what is counted and out of what total."""
from __future__ import annotations

import subprocess
from collections import Counter
from html import escape as e
from pathlib import Path

TEMPLATE = Path(__file__).with_name("feature_map.html")


def _n(x) -> str:
    return f'<span class="n">{x:,}</span>'


def _ul(items, search=True) -> str:
    return "<ul>" + "".join(f'<li class="path"{f" data-s={chr(34)}{e(i)}{chr(34)}" if search else ""}>{e(i)}</li>' for i in items) + "</ul>"


def _head(root: Path) -> str:
    try:
        return subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()[:8]
    except OSError:
        return ""


def render(ld) -> str:
    fm, root = ld.fmap, Path(ld.root)
    names = {f.id: f.name for f in fm.features}
    total = len(fm.marker)
    by = Counter(fm.marker.values())
    own = Counter(fm.file_feature.values())
    parts = []

    note = ""
    if fm.grouping == "similarity":
        note = ('<p class="note">The app has no URLs at all, so screens are grouped by how much of their code they share '
                "(similarity grouping), not by URL section.</p>")
    parts.append(
        '<section id="tldr"><h2>TL;DR</h2>'
        f'<p class="def">source files of the current code that are not tests (platform variants count as one file), out of {total:,} such files.</p>'
        f"<p>{_n(len(fm.features))} features from {_n(len(fm.screens))} screens. A feature is a URL section (the first URL segment; "
        f"<code>/</code> is Home); a screen is one file registered as a route. {_n(by.get('feature', 0))} files are used by exactly 1 feature, "
        f"{_n(by.get('few', 0))} by 2-3, {_n(by.get('app-wide', 0))} by 4 or more, {_n(by.get('shell', 0))} are the shell, "
        f"{_n(by.get('ignored screens only', 0))} are used by ignored screens only and {_n(by.get('not found', 0))} are reached by nothing.</p>{note}"
        f"<p class=\"sub\">Ignored screens: {len(fm.ignored)}"
        + (": " + ", ".join(e(f"{s.route} ({', '.join(f'{g}, {src}' for g, src in s.ignored_by)})") for s in fm.ignored) if fm.ignored else "") + ". Shell roots: "
        + (", ".join(f"<code>{e(r)}</code>" for r in fm.shell_roots) or "none") + ".</p></section>")

    feats = []
    for f in fm.features:
        reach_n = len(f.files)
        scr = "".join(
            f'<li data-s="{e(s.route + " " + s.file)}"><b>{e(s.route)}</b>'
            + (f' <span class="sub">{e(s.url)}</span>' if s.url and s.url != s.route else "")
            + (f' <span class="sub">(also {e(", ".join(x for x in s.routes if x != s.route))})</span>' if len(s.routes) > 1 else "")
            + f' <span class="path">{e(s.file)}</span></li>' for s in f.screens)
        sec = "".join(f'<li data-s="{e(n + " " + p)}">{e(n)} <span class="path">{e(p)}</span></li>' for n, p in f.sections)
        mine = sorted(p for p, fid in fm.file_feature.items() if fid == f.id)
        text = " ".join([f.name, f.id, *(s.route + " " + s.file for s in f.screens), *(n + " " + p for n, p in f.sections), *mine])
        feats.append(
            f'<details data-s="{e(text)}"><summary><b>{e(f.name)}</b><span class="meta">{_n(len(f.screens))} screen{"" if len(f.screens) == 1 else "s"} · '
            f'{_n(reach_n)} files used · {_n(len(mine))} only this feature</span></summary><div>'
            f'<p class="sub">id <code>{e(f.id)}</code></p>'
            f"<h4>Screens</h4><ul>{scr}</ul>"
            f"<h4>Sections, in render order</h4>" + (f"<ol>{sec}</ol>" if sec else '<p class="sub">none: the screen renders no component of its own</p>')
            + f"<details><summary>Files used only by this feature ({len(mine)})</summary><div>{_ul(mine)}</div></details></div></details>")
    parts.append(
        '<section id="features"><h2>Features</h2>'
        f'<p class="def">per feature: screens = files registered as routes in the feature; files used = source files in the reachable set of any '
        f"of its screens; only this feature = those that no other feature uses; out of {total:,} source files.</p>" + "".join(feats) + "</section>")

    few = sorted(p for p, m in fm.marker.items() if m == "few")
    rows = "".join(f'<tr data-s="{e(p + " " + " ".join(names[i] for i in fm.used_by[p]))}"><td class="path">{e(p)}</td>'
                   f'<td>{e(", ".join(names[i] for i in fm.used_by[p]))}</td></tr>' for p in few)
    parts.append(
        '<section id="few"><h2>Files used by 2-3 features</h2>'
        f'<p class="def">source files used by 2 or 3 features, out of {total:,} source files: {_n(len(few))}.</p>'
        f"<details><summary>Show the {len(few):,} files with the features that use them</summary><div><table><tr><th>file</th><th>features</th></tr>{rows}</table></div></details></section>")

    wide = sorted(p for p, m in fm.marker.items() if m == "app-wide")
    parts.append(
        '<section id="app-wide"><h2>Files used by 4 or more features</h2>'
        f'<p class="def">source files used by 4 or more features, out of {total:,} source files: {_n(len(wide))}.</p>'
        f"<details><summary>Show the {len(wide):,} files</summary><div><ul>"
        + "".join(f'<li class="path" data-s="{e(p)}">{e(p)} <span class="sub">{len(fm.used_by[p])} features</span></li>' for p in wide)
        + "</ul></div></details></section>")

    for key, title, text in (
            ("shell", "Shell", "reached from an app root (index, App, a root layout) and by no screen"),
            ("ignored screens only", "Ignored screens only", "reached only by ignored screens"),
            ("not found", "Not found", "reached by no screen, no app root and no ignored screen")):
        fl = sorted(p for p, m in fm.marker.items() if m == key)
        parts.append(
            f'<section id="{key.replace(" ", "-")}"><h2>{title}</h2><p class="def">source files {text}, out of {total:,} source files: {_n(len(fl))}.</p>'
            f"<details><summary>Show the {len(fl):,} files</summary><div>{_ul(fl)}</div></details></section>")

    title = f"Feature map of {root.name}"
    sub = f"{e(str(root))} · HEAD {e(_head(root))} · grouping: {e(fm.grouping)}"
    return TEMPLATE.read_text().replace("__TITLE__", e(title)).replace("__SUB__", sub).replace("__CONTENT__", "\n".join(parts))
