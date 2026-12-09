# appxray

Map a React app into its **features**: which screens and files each feature uses, which files it shares with other
features, and which files every feature leans on. appxray writes one interactive HTML page you can open offline.

Code-structure tools draw every file and let an algorithm group them. appxray starts from the other end: **the people who
know the product name the features**, and the code is fitted into them. When nobody has named them yet, appxray falls
back to grouping screens by URL, and the map says so on every feature it guessed.

No AI and no network: the map comes from parsing the code, so the same commit gives the same map, byte for byte, on
every run.

**[Try the live example](https://inwu-g.github.io/appxray/)**: click through the map in your browser, nothing to install.

![The appxray feature map of the Bluesky app: features as circles, joined by the files they share](docs/map.png)

![Opening the Home feature into its screen and files](docs/map.gif)

<sub>The map of [Bluesky's social-app](https://github.com/bluesky-social/social-app) (MIT) with no configuration, so every
feature here is the URL fallback.</sub>

## Install

```
git clone https://github.com/inwu-g/appxray && cd appxray
python3 -m venv .venv && .venv/bin/pip install -e .
```

Python 3.11 or newer. `.venv/bin/appxray` is the command; add it to your PATH or alias it.

## Use

```
appxray map path/to/app          # writes path/to/app/.appxray/out/map.html and prints the path
open path/to/app/.appxray/out/map.html
```

| Command | What it does |
|---|---|
| `appxray map <app>` | The feature graph as one offline HTML page. `-o FILE` to write elsewhere, `--json FILE` for the data. |
| `appxray catalog <app>` | Writes `.appxray/catalog-info.draft.yaml`: the current map as an editable feature list. |
| `appxray list <app>` | The same map as a plain list page. |
| `appxray init <app>` | Detects framework and routes; writes `.appxray/detected.toml` and a `config.toml` to edit. |
| `appxray config <app>` | Every setting and where its value comes from (default, detected, catalog, user). |

appxray only reads the repo (committed and staged files, via git) and writes inside `.appxray/`. The page makes no
network requests: the data and the drawing library are inside the file.

**Monorepo?** Point appxray at the app's own folder (`appxray map repo/apps/web`). Run on the root, it lists the folders
that look like apps. Only files inside that folder are mapped: shared code in sibling `packages/` is not followed yet.

## Where the features come from

appxray uses the first of these that exists, feature by feature, and the page's banner shows which:

1. **Feature ontology** (preferred): `catalog-info.yaml` in the app root (or `.appxray/catalog-info.yaml`), in
   [Backstage's catalog format](https://backstage.io/docs/features/software-catalog/descriptor-format) with a
   `Feature` kind. Other kinds in the file are ignored, so an existing Backstage file can hold the features too.
2. **Your config**: extra entry points and groups in `.appxray/config.toml`.
3. **Fallback**: screens found by the router, grouped by the first part of their URL (`/settings/account` → settings).
   An app with no URLs at all is grouped by which files its screens reach. Fallback features have a dashed outline.

```yaml
apiVersion: appxray/v1alpha1
kind: Feature
metadata:
  name: checkout
  title: Checkout
  description: Cart, payment and order confirmation
spec:
  routes: ["/cart", "/cart/*", "/checkout/*"]       # globs over route names and URLs
  entryPoints: [src/screens/Checkout/index.tsx]   # screens the router does not list
```

The quickest start: run `appxray catalog <app>`, edit the draft (rename, merge, split, describe), save it as
`catalog-info.yaml` in the app root. A draft file is never read until you rename it. A full example is in
[`examples/catalog-info.yaml`](examples/catalog-info.yaml).

`.appxray/config.toml` (all optional):

```toml
framework = "nextjs-app"                    # skip detection

[features]
rename = { "settings" = "Account" }         # rename a feature
group = { "/help/*" = "Support" }           # move screens (route or URL glob) into a feature

[entry_points]
extra = ["src/screens/Login.tsx"]           # screens the router does not list
ignore = ["/old/*"]                         # more routes that are not features (adds to the default list)
keep = ["/dev/*"]                           # undo a default ignore for these routes
default_ignore = true                       # false turns the default list off
shell = ["src/App.tsx"]                     # files that start the app (default: detected)

[ignore]
paths = ["src/generated/"]                  # never read these
```

## Ignored screens

Debug and test screens are left out by default: `/debug`, `/debug/*`, `/dev`, `/dev/*`, `/sys/*` and `*Tester` (globs
over route names and URLs). Nothing is hidden silently: the map has an **Ignored screens** node that lists each one with
the pattern that matched it, and `appxray map` prints them. To bring one back, list its route under `keep`, or name it in
your feature ontology or a group.

## Reading the map

- **Features** are circles; a circle's area grows with the number of files the feature uses. A **line** between two
  features means they share files that at most one other feature also uses; the number is how many, and the line is
  thicker the more there are.
- **Position** comes from a physics layout: features that share more files are pulled closer, and all features push
  each other apart. Only "close" means something; direction and exact distance do not.
- **Click a feature** to open it: its screens (purple) and the files only it uses (its colour) appear inside its
  circle, with arrows for *renders*, *calls a hook from* and *imports*. Open two features to see the files they share
  between them.
- **Shared core**: files used by 4 or more features. They are counted, not drawn, because they connect everything.
- **App shell**: code that wraps every screen (providers, layout) that no screen imports.
- **Cluster check** (the orange dashed rings): files whose imports cluster with a different feature than the one they
  belong to. They are flagged for review, never moved.

Every file gets one marker: used by 1 feature, 2–3, 4 or more (shared core), shell, ignored screens only, or reached by
nothing.

### How a file is placed

A screen's files are what it actually uses: appxray follows the **names** a file imports (a function, a component, a
hook), not whole files, so importing one helper from a big utility file does not pull in the rest of it.

### The cluster check, exactly

- Nodes: files used by 1–3 features. Edges: any renders / calls-a-hook / imports link between two of them,
  undirected, weight 1.
- Clusters: Louvain (networkx, resolution 1.0, seed 0).
- A cluster belongs to feature B when B owns at least 3 of its files and at least half of the feature-owned files in it.
- A file owned by feature A is flagged when its cluster belongs to a different feature B.

## What it supports

| | |
|---|---|
| Languages | JavaScript and TypeScript (`.js .jsx .ts .tsx .mjs .cjs`), parsed with tree-sitter. Not language-agnostic. |
| Routers | Next.js (app and pages), Expo Router, Remix, React Router, React Navigation; anything else via entry points |
| Imports | relative, tsconfig `paths` aliases, barrels and re-exports, platform variants (`.web.tsx`, `.native.tsx`), the repo's own workspace packages |

npm packages are not followed: a feature's files are the repo's own.

## Tested on

No configuration, no feature ontology (December 2026).

| App | Router | Result | What is wrong or missing |
|---|---|---|---|
| [Bluesky social-app](https://github.com/bluesky-social/social-app) `17393322e` | React Navigation | 19 features, 95 screens (4 of them ignored) | `NotFound` shows as a feature |
| [Next.js commerce](https://github.com/vercel/commerce) `f7521d5` | Next.js app | 4 features, 5 screens | nothing noticed |
| [cal.com](https://github.com/calcom/cal.com) `apps/web`, `ae027bb` | Next.js app + pages | 25 features, 81 screens | shared `packages/` not followed; 468 of 915 files reached by nothing (API routes among them); `e2e` and `icons` pages show as features |
| [Outline](https://github.com/outline/outline) `31ce117` | React Router | 3 features: **not usable** | routes built from helper functions (`path={draftsPath()}`) and lazy `Scenes.X.Component` are mostly not resolved |
| [Documenso](https://github.com/documenso/documenso) `apps/remix`, `bcd8407` | React Router 7 + `remix-flat-routes` | no screens: **not supported** | `+` route folders are not read |

## Limits

- **Same map is not the same as right map.** A rule that places a file wrongly places it wrongly every time, and the
  map has not been hand-checked against a labelled app yet. Check its screen list against your router before you rely
  on it: routes appxray could not read are simply missing.
- Shared code in a monorepo's `packages/` is not followed, and some route styles are not read (see Tested on).
- Big features are busy when opened; zoom in to read file names.

## Develop

```
.venv/bin/pip install -e '.[dev]' && .venv/bin/pytest -q
```

d3 (ISC license, `src/appxray/vendor/`) draws the graph.
