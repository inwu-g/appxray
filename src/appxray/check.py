"""`appxray check`: the rules for writing a feature ontology, checked against the map they produce.

Each finding has a level, the rule it belongs to (the numbers match the README's "Writing features"), and a message
that names the feature, page or pattern involved:

  error       the ontology says something the map cannot honour; fix it before trusting the map
              (rule 3: a feature matches no page, or a capability matches no page and no file; rule 4: two features
              claim one page, or two features' paths claim one file; rule 5: a listed page file or path does not exist)
  warning     probably a mistake (rule 1: a feature has no file of its own; rule 4: a page lies under another
              feature's paths; rule 6: routes the router declares that could not be read, so their pages are missing;
              rule 8: no description)
  suggestion  evidence for a different cut, never applied (rule 7: split or merge)
  list        pages no feature claims (rule 6)

Thresholds (not user settings):
  SPLIT_SHARE  a feature is suggested for splitting when it holds more than this share of the map's pages, and the
               map has at least SPLIT_MIN_PAGES pages
  MERGE_SHARE  two features are suggested for merging when the files they share (files used by both and by at most
               one more feature) are at least this share of the smaller one's non-core files (files it uses that at
               most 3 features use), and they share at least MERGE_MIN_FILES files"""
from __future__ import annotations

import fnmatch
from collections import defaultdict
from dataclasses import dataclass

from .features import anchor_match

SPLIT_SHARE = 0.5
SPLIT_MIN_PAGES = 4
MERGE_SHARE = 0.5
MERGE_MIN_FILES = 5
FEW_MAX = 3
LEVELS = ("error", "warning", "suggestion", "list")


@dataclass(frozen=True)
class Finding:
    level: str
    rule: int
    message: str

    def as_dict(self) -> dict:
        return {"level": self.level, "rule": self.rule, "message": self.message}


def _names(pg) -> list[str]:
    return [n for n in (*pg.routes, pg.url) if n]


def _claims(globs: list, pg) -> list[str]:
    return [g for g in globs if any(fnmatch.fnmatchcase(n, g) for n in _names(pg))]


def run(ld) -> list[Finding]:
    fm, st = ld.fmap, ld.settings
    cat = st.value("catalog") or []
    out: list[Finding] = []
    by_name = {f.name: f for f in fm.features}

    # rule 3: every ontology feature has at least one page; a capability needs a page or an anchored file instead
    for c in cat:
        f = by_name.get(c.title)
        if c.type == "capability":
            if f is None or not (f.pages or f.anchored):
                what = ", ".join([*c.routes, *c.pages, *c.paths]) or "no routes, pages or paths"
                out.append(Finding("error", 3, f"{c.title}: capability matches no page and no file ({what})"))
        elif f is None or not f.pages:
            what = ", ".join([*c.routes, *c.pages]) or "no routes and no pages"
            hint = "; a feature with no page of its own is `type: capability`" if c.paths else ""
            out.append(Finding("error", 3, f"{c.title}: matches no page ({what}){hint}"))

    # rule 4: one page, one feature. The same pattern in two features: the one written later wins. Different patterns
    # that match one page: the longest pattern wins.
    owner_of = defaultdict(list)
    for c in cat:
        for g in [*c.routes, *c.pages]:
            owner_of[g].append(c.title)
    for g, titles in owner_of.items():
        if len(set(titles)) > 1:
            out.append(Finding("error", 4, f"pattern {g} is listed in {' and '.join(dict.fromkeys(titles))}; "
                                           f"{titles[-1]} wins because it is written later"))
    for pg in fm.pages:
        hits = sorted({(len(g), g, c.title) for c in cat for g in _claims([*c.routes, *c.pages], pg)}, reverse=True)
        if len({t for _, _, t in hits}) > 1 and len({g for _, g, _ in hits}) > 1:   # one shared pattern: reported above
            parts = ", ".join(f"{t} ({g})" for _, g, t in sorted(hits, key=lambda h: h[2]))
            out.append(Finding("error", 4, f"page {pg.route} is claimed by {parts}; {hits[0][2]} wins because its "
                                           f"pattern is longest"))

    # rule 5: a listed page file exists
    manual = [e.file for e in ld.det.route_entries if e.framework == "manual" and e.file]
    for c in cat:
        for g in c.pages:
            if not any(fnmatch.fnmatch(f, g) for f in manual):
                out.append(Finding("error", 5, f"{c.title}: page file {g} does not exist (or is git-ignored)"))
    paths = [p for p in ld.graph.paths if p in fm.marker] + sorted(ld.graph.variant_of)
    anchors = st.value("anchors") or {}
    for g, title in anchors.items():
        if not any(anchor_match(g, p) for p in paths):
            out.append(Finding("error", 5, f"{title}: path {g} matches no file (or it is git-ignored)"))
    cat_pages = {g for c in cat for g in c.pages}
    for g in st.value("extra_pages") or []:
        if g not in cat_pages and not any(fnmatch.fnmatch(f, g) for f in manual):
            out.append(Finding("error", 5, f"config pages.extra: {g} matches no file"))

    # rule 4 for paths: one file, one feature. The same path in two features: the later one wins (as for routes).
    # Two paths of different features over one file: the longest wins.
    path_owner = defaultdict(list)
    for c in cat:
        for g in c.paths:
            path_owner[g].append(c.title)
    for g, titles in path_owner.items():
        if len(set(titles)) > 1:
            out.append(Finding("error", 4, f"path {g} is listed in {' and '.join(dict.fromkeys(titles))}; "
                                           f"{titles[-1]} wins because it is written later"))
    overlap = defaultdict(int)
    for p in paths:
        hits = sorted({(len(g), g, t) for g, t in anchors.items() if anchor_match(g, p)}, reverse=True)
        if len({t for _, _, t in hits}) > 1:
            overlap[tuple((g, t) for _, g, t in hits)] += 1
    for hits, n in sorted(overlap.items()):
        parts = ", ".join(f"{t} ({g})" for g, t in hits)
        out.append(Finding("error", 4, f"{n} file{'' if n == 1 else 's'} under {parts}; {hits[0][1]} gets "
                                       f"{'it' if n == 1 else 'them'} because its path is longest"))
    for pg in fm.pages:
        hits = sorted({(len(g), g, t) for g, t in anchors.items() if anchor_match(g, pg.file)}, reverse=True)
        mine = next((f.name for f in fm.features if pg in f.pages), None)
        if hits and hits[0][2] != mine:
            out.append(Finding("warning", 4, f"page {pg.route} ({pg.file}) lies under {hits[0][2]}'s path {hits[0][1]} "
                                             f"but belongs to {mine}: a page follows its route, not its folder"))

    # rule 1: a feature with no file of its own is probably not a separate feature
    own = defaultdict(int)
    for p, fid in fm.file_feature.items():
        own[fid] += 1
    for f in fm.features:
        if f.pages and not own[f.id]:
            out.append(Finding("warning", 1, f"{f.name}: has no file of its own; everything it uses is shared with "
                                             f"other features. Is it a separate feature?"))

    # rule 8: an ontology feature has a description
    for c in cat:
        if c.title in by_name and not c.description.strip():
            out.append(Finding("warning", 8, f"{c.title}: no description"))

    # rule 7: split or merge, from the map's own numbers
    n_pages = sum(len(f.pages) for f in fm.features)
    if n_pages >= SPLIT_MIN_PAGES:
        for f in fm.features:
            if len(f.pages) > SPLIT_SHARE * n_pages:
                out.append(Finding("suggestion", 7, f"{f.name}: holds {len(f.pages)} of {n_pages} pages; "
                                                    f"consider splitting it"))
    noncore = defaultdict(set)
    pair = defaultdict(int)
    for p, ids in fm.used_by.items():
        if len(ids) <= FEW_MAX:
            for i in ids:
                noncore[i].add(p)
            ids = sorted(ids)
            for a in range(len(ids)):
                for b in range(a + 1, len(ids)):
                    pair[(ids[a], ids[b])] += 1
    name = {f.id: f.name for f in fm.features}
    for (a, b), n in sorted(pair.items()):
        small = min(len(noncore[a]), len(noncore[b]))
        if small and n >= MERGE_MIN_FILES and n >= MERGE_SHARE * small:
            out.append(Finding("suggestion", 7, f"{name[a]} and {name[b]}: share {n} files, {round(100 * n / small)}% "
                                                f"of the smaller one's own and shared files; consider merging them"))

    # rule 6, first half: routes the router declares but appxray could not read are missing from the map entirely
    unread = ld.det.unresolved
    if unread:
        shown = "; ".join(f"{e.route} ({e.declared_in}:{e.line}{', ' + e.note if e.note else ''})" for e in unread[:5])
        out.append(Finding("warning", 6, f"{len(unread)} route{'' if len(unread) == 1 else 's'} could not be read, so "
                                         f"{'its page is' if len(unread) == 1 else 'their pages are'} missing from the map: "
                                         f"{shown}{' ...' if len(unread) > 5 else ''} (list them under pages: extra:)"))

    # rule 6: pages no feature claims (only meaningful once features have been named)
    globs = list((st.value("group") or {}).keys())
    if cat or globs:
        free = [pg for pg in fm.pages if not _claims(globs, pg)]
        for pg in free:
            out.append(Finding("list", 6, f"page {pg.route} ({pg.file}) is in no named feature"))
    else:
        out.append(Finding("list", 6, f"no feature is named yet: all {len(fm.features)} features are the fallback "
                                      f"(`appxray catalog` writes a draft to start from)"))
    return sorted(out, key=lambda x: (LEVELS.index(x.level), x.rule))


def text(findings: list[Finding]) -> str:
    if not findings:
        return "No findings: every rule holds."
    lines, last = [], None
    for f in findings:
        if f.level != last:
            n = sum(1 for x in findings if x.level == f.level)
            lines.append(f"{f.level}s ({n})" if f.level != "list" else f"unclaimed ({n})")
            last = f.level
        lines.append(f"  [rule {f.rule}] {f.message}")
    return "\n".join(lines)
