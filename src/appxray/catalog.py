"""The feature ontology: which features an app has, named by the people who know it.

Format: Backstage's catalog file (https://backstage.io/docs/features/software-catalog/descriptor-format), with one
kind of appxray's own, `Feature`. Other kinds (Component, System, API, ...) may sit in the same file and are ignored.

    apiVersion: appxray/v1alpha1
    kind: Feature
    metadata:
      name: messages                  # id
      title: Direct messages          # shown name (defaults to name)
      description: Chat with people you follow
    spec:
      routes: ["/messages", "/messages/*"]      # globs over a page's route names and URLs (the usual way)
      pages: [src/InboxModal.tsx]               # pages the router does not list (modals, sheets)
      paths: [src/features/messages/]           # anchors: files here belong to the feature however many pages use them
      type: feature                             # or `capability`: a feature with no page of its own (telemetry, graphql)

A path is a folder (`src/telemetry/` or `src/telemetry`: every file under it), a file, or a glob (`src/*/telemetry/**`).

Files read, in this order: `<repo>/catalog-info.yaml`, then `<repo>/.appxray/catalog-info.yaml`. `appxray catalog` writes a
draft (`.appxray/catalog-info.draft.yaml`) from the current map; it is never read until someone renames it."""
from __future__ import annotations

import glob
from dataclasses import dataclass, field
from pathlib import Path

import yaml

FILES = ("catalog-info.yaml", ".appxray/catalog-info.yaml")
DRAFT = ".appxray/catalog-info.draft.yaml"
API_VERSION = "appxray/v1alpha1"
TYPES = ("feature", "capability")


class CatalogError(ValueError):
    pass


@dataclass
class Feature:
    name: str
    title: str
    description: str = ""
    routes: list = field(default_factory=list)
    pages: list = field(default_factory=list)
    file: str = ""
    paths: list = field(default_factory=list)          # anchors: repo paths, folders or globs
    type: str = "feature"                              # "feature" | "capability" (needs no page)


def _strs(v, rel, key) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [v]
    if not isinstance(v, list):
        raise CatalogError(f"{rel}: `{key}` should be a list")
    return [str(x) for x in v]


def load(root) -> list[Feature]:
    root = Path(root)
    out = []
    for rel in FILES:
        p = root / rel
        if not p.is_file():
            continue
        try:
            docs = [d for d in yaml.safe_load_all(p.read_text()) if d]
        except yaml.YAMLError as e:
            raise CatalogError(f"{rel}: not valid YAML ({e.__class__.__name__})") from e
        for d in docs:
            if not isinstance(d, dict) or str(d.get("kind", "")).lower() != "feature":
                continue
            meta, spec = d.get("metadata") or {}, d.get("spec") or {}
            name = str(meta.get("name") or "").strip()
            if not name:
                raise CatalogError(f"{rel}: a Feature has no metadata.name")
            if "entryPoints" in spec:
                raise CatalogError(f"{rel}: feature {name}: `entryPoints` is now `pages`")
            kind = str(spec.get("type") or "feature").lower()
            if kind not in TYPES:
                raise CatalogError(f"{rel}: feature {name}: `type` is {kind!r}; expected {' or '.join(TYPES)}")
            out.append(Feature(name=name, title=str(meta.get("title") or name), description=str(meta.get("description") or ""),
                               routes=_strs(spec.get("routes"), rel, "routes"),
                               pages=_strs(spec.get("pages"), rel, "pages"), file=rel,
                               paths=_strs(spec.get("paths"), rel, "paths"), type=kind))
    return out


def as_settings(features: list[Feature]) -> tuple[dict, list]:
    """(group, extra pages) in the config's terms: every route glob and every page file moves the matching
    pages into the feature's title (an extra page's route is its file path)."""
    group, extra = {}, []
    for f in features:
        for r in f.routes:
            group[r] = f.title
        for e in f.pages:
            group[e] = f.title
            if e not in extra:
                extra.append(e)
    return group, extra


def anchors(features: list[Feature]) -> dict:
    """{path glob: feature title} for every feature's `paths`."""
    return {p: f.title for f in features for p in f.paths}


def draft(fmap, catalog: list[Feature] | None = None) -> str:
    """A catalog that reproduces the current map, for a person to review, rename and commit."""
    head = ("# Draft feature ontology written by `appxray catalog`. Review it: rename, merge or split features, add\n"
            "# descriptions, then save it as catalog-info.yaml in the repo root. appxray never reads this draft file.\n")
    docs = []
    for f in fmap.features:
        routes, files = [], []
        for sc in f.pages:
            for e in sc.route_entries:
                if e.framework == "manual":
                    files.append(e.file)
                elif glob.escape(e.route) not in routes:
                    routes.append(glob.escape(e.route))    # a route like /p/[id] is literal text, not a glob
        spec = {}
        known = next((c for c in catalog or [] if c.title == f.name), None)
        if known is not None and known.type != "feature":
            spec["type"] = known.type
        if routes:
            spec["routes"] = sorted(routes)
        if files:
            spec["pages"] = sorted(set(files))
        if f.paths:
            spec["paths"] = list(f.paths)
        docs.append({"apiVersion": API_VERSION, "kind": "Feature",
                     "metadata": {"name": _slug(f.name), "title": f.name}, "spec": spec})
    return head + yaml.safe_dump_all(docs, sort_keys=False, explicit_start=True)


def _slug(s: str) -> str:
    out = "".join(c.lower() if c.isalnum() else "-" for c in s).strip("-")
    while "--" in out:
        out = out.replace("--", "-")
    return out or "feature"
