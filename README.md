# appxray

Map a React app into its **features**: which pages and files each feature uses, which files it shares with other
features, and which files every feature leans on. appxray writes one interactive HTML page you can open offline.

Code-structure tools draw every file and let an algorithm group them. appxray starts from the other end: **the people who
know the product name the features**, and the code is fitted into them. When nobody has named them yet, appxray falls
back to grouping pages by URL, and the map says so on every feature it guessed.

No AI and no network: the map comes from parsing the code, so the same commit gives the same map, byte for byte, on
every run. That is what makes **`appxray diff`** possible: compare two commits and every difference comes from the
change, so a pull request can show which features it touched.

**[Try the live example](https://inwu-g.github.io/appxray/)**: click through the map in your browser, nothing to install.
**[And a real diff](https://inwu-g.github.io/appxray/diff.html)**: what Bluesky's "Activity feed" pull request did to its map.

![The appxray feature map of the Bluesky app: features as circles, joined by the files they share](docs/map.png)

![Opening the Home feature into its page and files](docs/map.gif)

<sub>The map of [Bluesky's social-app](https://github.com/bluesky-social/social-app) (MIT) with no configuration, so every
feature here is the URL fallback, coloured by how shared its files are.</sub>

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
| `appxray map <app>` | The feature graph as one offline HTML page. `-o FILE` to write elsewhere, `--json FILE` for the data, `--mermaid FILE` for the feature graph as [Mermaid](https://mermaid.js.org/) (GitHub draws it in a README or pull request), `--graphml FILE` for the file graph (Gephi, yEd, Cytoscape; each file carries its features and marker). |
| `appxray catalog <app>` | Writes `.appxray/catalog-info.draft.yaml`: the current map as an editable feature list. |
| `appxray check <app>` | Checks your feature ontology against the rules below. Exit code 1 when there is an error, so it can run in CI. |
| `appxray diff <app> --base REF` | How a change moves the map: the map at `REF` against the working tree (or `--head REF`). Prints a summary (`--markdown` for a pull request comment) and writes a map page with the changes marked. |
| `appxray list <app>` | The same map as a plain list page. |
| `appxray init <app>` | Detects framework and routes; writes `.appxray/detected.yaml` and a `config.yaml` to edit. |
| `appxray config <app>` | Every setting and where its value comes from (default, detected, catalog, user). |

appxray only reads the repo (committed and staged files, via git) and writes inside `.appxray/`. The page makes no
network requests: the data and the drawing library are inside the file.

**Monorepo?** Point appxray at the app's own folder (`appxray map repo/apps/web`). Run on the root, it lists the folders
that look like apps. Only files inside that folder are mapped: shared code in sibling `packages/` is not followed yet.

## Features, pages and files

Three levels, and you only set the first:

| Level | Who sets it | Example |
|---|---|---|
| **Feature** | you, by name | Settings |
| **Pages** | the router finds them; you point a feature at them | `/settings`, `/settings/account`, a delete-account modal |
| **Files** | always worked out, never set by hand | `AccountForm.tsx`, `usePrivacy.ts` |

A **page** is anything the user sees as a whole: a route's screen, or a modal or sheet with no URL. A feature's files
are every file its pages actually use, so moving a page moves its files with it.

A feature can also own a folder (**`paths`**, its anchors): every file under it belongs to that feature however many
pages use it, and the feature grows from those files too. That is how code with no page of its own (telemetry, a
GraphQL client, a chat widget shown on many pages) gets a home instead of landing in the shared core. A feature made
only of folders is a **capability** (`type: capability`).

## Where the features come from

appxray uses the first of these that exists, feature by feature, and the page's banner shows which:

1. **Feature ontology** (preferred): `catalog-info.yaml` in the app root (or `.appxray/catalog-info.yaml`), in
   [Backstage's catalog format](https://backstage.io/docs/features/software-catalog/descriptor-format) with a
   `Feature` kind. Other kinds in the file are ignored, so an existing Backstage file can hold the features too.
2. **Your config**: extra pages and groups in `.appxray/config.yaml`.
3. **Fallback**: pages found by the router, grouped by the first part of their URL (`/settings/account` → settings).
   An app with no URLs at all is grouped by which files its pages reach. A listed page no feature claims becomes a
   feature of its own, named after its file. Fallback features have a dashed outline.

```yaml
apiVersion: appxray/v1alpha1
kind: Feature
metadata:
  name: settings
  title: Settings
  description: Account, privacy and notification preferences
spec:
  routes: ["/settings", "/settings/*"]          # the pages, by URL: the usual way
  pages: [src/screens/DeleteAccountModal.tsx]   # only pages the router does not know (modals, sheets)
  paths: [src/features/settings/]               # anchors: files here are Settings' however many pages use them
---
apiVersion: appxray/v1alpha1
kind: Feature
metadata:
  name: telemetry
  title: Telemetry
  description: Usage events sent from every page
spec:
  type: capability                              # no page of its own; exempt from "every feature has a page"
  paths: [src/telemetry/]
```

A path is a folder (`src/telemetry/`, every file under it), a file, or a glob (`src/*/telemetry/**`). Page files are
never taken by a path: a page follows its route. A page's reach stops at another feature's anchored files (it uses
them, it does not absorb what is behind them), so the files only a feature's own pages and anchors lead to join that
feature: what a chat widget renders stays with Chat even when five pages show the widget. The map shows, for each
feature, which capabilities it uses.

The quickest start: run `appxray catalog <app>`, edit the draft (rename, merge, split, describe), save it as
`catalog-info.yaml` in the app root, then run `appxray check <app>`. A draft file is never read until you rename it. A
full example is in [`examples/catalog-info.yaml`](examples/catalog-info.yaml).

## Writing features

**Name features, point them at pages by URL, and list a page file only when it has no URL.** The rules, and what
`appxray check` (and the map's "Ontology check" box) reports for each:

| # | Rule | Checked |
|---|---|---|
| 1 | **A feature is something a user would name**: checkout, messages, settings. Not a code area (utils, api, components): shared code such as a design system or auth state lands in the shared core by itself. Code with no page that you still want to see as one thing (telemetry, GraphQL) is a `capability` with `paths`. | warning when a feature has no file of its own |
| 2 | **Name it in the product's words**: the menu or help-page name, not the folder name. | no |
| 3 | **Every feature has at least one page**, except a `capability`, which needs a page or a file under its `paths`. | error (a feature with `paths` and no page is told to become a capability) |
| 4 | **One page, one feature; one file, one feature**: two features must not claim the same page, nor the same file through `paths`. | error, naming both and the one that wins today (the longest pattern); warning when a page lies under another feature's path |
| 5 | **Prefer routes over files**: URL patterns survive refactors. List a file only for a page with no URL. | error when a listed file or a path matches nothing |
| 6 | **Cover the whole app**: the goal is no dashed fallback feature left. | lists the pages no feature claims |
| 7 | **Split or merge by evidence.** | suggestion (never applied) when a feature holds more than half of the pages, or two features share at least 5 files and at least half of the smaller one's non-core files |
| 8 | **One-sentence description**, in the user's words. | warning when missing |

Routes are globs over a page's route names and URLs: `/settings/*` matches `/settings/account`. In YAML, quote a
pattern that starts with `*` (`"*Tester"`). When two patterns match one page, the longest wins; that is reported as an
error (rule 4) because it is easy to do by accident.

On the Bluesky example with no ontology, `appxray check` finds (search results reuse profile cards, so whoever names
Bluesky's features decides whether these are one feature or two):

```
suggestions (1)
  [rule 7] profile and search: share 50 files, 98% of the smaller one's own and shared files; consider merging them
unclaimed (1)
  [rule 6] no feature is named yet: all 18 features are the fallback (`appxray catalog` writes a draft to start from)
```

## Edit features in the browser

Press **Edit features** on the map: rename features, add descriptions, move a page to another feature (or a new
one), merge two features by giving them one name. The map redraws as you go and marks what differs from the generated
map, the same way `appxray diff` does, and the ontology check updates. **Download catalog-info.yaml** writes your
edits as a feature ontology; put it in the app root and the CLI draws the same map. A feature's `paths` and `type` go with it
when you rename or merge it, and are written back into the file. Edits stay in the browser tab
until you download (the cluster check is not re-run for edits). Try it on the [live example](https://inwu-g.github.io/appxray/).

## Feature diff

```
appxray diff path/to/app --base main                 # your working tree against main
appxray diff path/to/app --base HEAD~1 --head HEAD   # two commits
```

Both sides are mapped the same way (the base in a temporary `git worktree`, with the config and ontology committed at
that ref) and features are matched by name. On Bluesky's [Activity feed pull request](https://github.com/bluesky-social/social-app/commit/1917863c9),
`appxray diff --base 1917863c9^ --head 1917863c9 --markdown` prints:

> 0 features added, 0 removed, 1 changed, 17 unchanged; 20 files changed feature, 4 of them became shared core
>
> | | Feature | Change |
> |---|---|---|
> | ~ | **atmosphere** (changed) | +1 page (src/screens/Atmosphere/ActivityList/index.tsx); files +14 −2 |

followed by the 20 files with the features that used them before and after. On the
[diff page](https://inwu-g.github.io/appxray/diff.html) unchanged features are faded, a changed feature carries its
"+15 −2" (pages and files gained and lost), and opening it rings the files it gained in green.

How it counts: a feature's "+" is files it started using that at most 2 other features use; "−" is files it stopped
using. A file that becomes shared core (used by 4 or more features) is listed once under "became shared core", not
added to every feature.

## Config

`.appxray/config.yaml` (all optional; `appxray init` writes a commented starter file):

```yaml
framework: nextjs-app                 # skip detection

features:
  rename: {settings: Account}         # rename a feature
  group: {"/help/*": Support}         # move pages (route or URL glob) into a feature
  paths: {src/telemetry/: Telemetry}  # anchors: files under a folder belong to a feature (a new name makes a capability)

pages:
  extra: [src/LoginModal.tsx]         # pages the router does not list
  ignore: ["/old/*"]                  # more routes that are not features (adds to the default list)
  keep: ["/dev/*"]                    # undo a default ignore for these routes
  default_ignore: true                # false turns the default list off

shell: [src/App.tsx]                  # files that start the app (default: detected)

ignore:
  paths: [src/generated/]             # never read these
```

A list setting also takes one string (`extra: src/LoginModal.tsx`). A wrong type or an unknown section is an error that
names the file and the setting, never silently ignored.

## Ignored pages

Debug, test and "page not found" pages are left out by default: `/debug`, `/debug/*`, `/dev`, `/dev/*`, `/sys/*`,
`*Tester`, `*NotFound`, `/404` and `/not-found` (globs over route names and URLs). Nothing is hidden silently: the map has an **Ignored pages** node that lists each one with
the pattern that matched it, and `appxray map` prints them. To bring one back, list its route under `pages: keep:`, or
name it in your feature ontology or a group.

## Reading the map

- **Features** are circles; a circle's area grows with the number of files the feature uses. A **line** between two
  features means they share files that at most one other feature also uses; the number is how many, and the line is
  thicker the more there are.
- **Position** comes from a physics layout: features that share more files are pulled closer, and all features push
  each other apart. Only "close" means something; direction and exact distance do not.
- **Colour** (switch it in the key at the bottom right): *how shared* runs from grey (the feature's files are its own)
  to red (most are shared with 1–2 other features; the shared core is not counted). *App area* gives each first URL
  part (`/settings`, `/admin`) a hue and each feature in it a shade. The map opens in app area when an area holds two
  or more features, else in how shared: the URL fallback makes one feature per area, so there it would say nothing.
- **Click a feature** to open it: its pages (purple) and the files only it uses (its colour) appear inside its
  circle, with arrows for *renders*, *calls a hook from* and *imports*. Open two features to see the files they share
  between them.
- **Shared core**: files used by 4 or more features. They are counted, not drawn, because they connect everything.
- **App shell**: code that wraps every page (providers, layout) that no page imports.
- **Cluster check** (press the button to show it): files whose imports cluster with a different feature than the one
  they belong to get an orange dashed ring, and each feature shows how many it has. They are flagged for review, never
  moved; the map stays clean until you ask.

Every file gets one marker: used by 1 feature, 2–3, 4 or more (shared core), shell, ignored pages only, or reached by
nothing.

### How a file is placed

A page's files are what it actually uses: appxray follows the **names** a file imports (a function, a component, a
hook), not whole files, so importing one helper from a big utility file does not pull in the rest of it.

With anchors (`paths`): an anchored file belongs to its feature, and the walk from every page stops there; each feature
also walks from its own anchored files. A file is then "used by" the features whose pages or anchors reach it, so a
file that only one feature leads to is that feature's.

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
| Routers | Next.js (app and pages), Expo Router, Remix, React Router, React Navigation; anything else by listing pages |
| Route paths | strings, and constants: `ROUTES.settings`, `` `${BASE}/x` ``, `"/a" + b`, a function whose one return is such an expression (`draftsPath()`, `p("users")`), `cond ? "/" : "/home"` (both). React Router route arrays held in a const, returned by a function, spread, or joined with `.concat`; `lazy: () => import(…)` and `lazy()` components. A path that is none of these is listed as not read, never guessed |
| Imports | relative, tsconfig `paths` aliases, barrels and re-exports, platform variants (`.web.tsx`, `.native.tsx`), the repo's own workspace packages |

npm packages are not followed: a feature's files are the repo's own.

## Tested on

No configuration, no feature ontology (December 2026).

| App | Router | Result | What is wrong or missing |
|---|---|---|---|
| [Bluesky social-app](https://github.com/bluesky-social/social-app) `17393322e` | React Navigation | 18 features, 95 pages (5 of them ignored) | `check`: profile and search share 50 files (98%), maybe one feature |
| [Next.js commerce](https://github.com/vercel/commerce) `f7521d5` | Next.js app | 4 features, 5 pages | `check`: Home shares most of its files with product and search |
| [cal.com](https://github.com/calcom/cal.com) `apps/web`, `ae027bb` | Next.js app + pages | 25 features, 81 pages | shared `packages/` not followed; 468 of 915 files reached by nothing (API routes among them); `e2e` and `icons` pages show as features (`check` warns about `e2e`) |
| [Outline](https://github.com/outline/outline) `31ce117` | React Router | 10 features, 12 pages (was 3 and 3 before route constants were read) | settings pages come from a runtime list (`config.path`) and `settingsPath(...args)`, so 17 routes are listed as not read; `/:tab?` (Home with a tab) shows as a fallback feature of its own |
| [Documenso](https://github.com/documenso/documenso) `apps/remix`, `bcd8407` | React Router 7 + `remix-flat-routes` | no pages: **not supported** | `+` route folders are not read |

## Limits

- **Same map is not the same as right map.** A rule that places a file wrongly places it wrongly every time, and the
  map has not been hand-checked against a labelled app yet. Check its page list against your router before you rely
  on it: routes appxray could not read are simply missing.
- Shared code in a monorepo's `packages/` is not followed, and some route styles are not read (see Tested on).
- Big features are busy when opened; zoom in to read file names.

## Develop

```
.venv/bin/pip install -e '.[dev]' && .venv/bin/pytest -q
```

d3 (ISC license, `src/appxray/vendor/`) draws the graph.
