"""Anchors (`spec.paths`): files under a feature's folder belong to it however many pages use them; a feature grows
from its anchors as well as its pages; a capability (`spec.type: capability`) needs no page."""
import yaml

from appxray import catalog
from appxray.check import run
from appxray.cli import main
from appxray.features import anchor_match, load_map
from appxray.web import export
from fixtures.apps import write_repo

APP = {
    "package.json": '{"dependencies": {"next": "*", "react": "*"}}',
    "app/page.tsx": "import {track} from '../src/telemetry'\nimport {ChatWidget} from '../src/chat/ChatWidget'\n"
                    "export default () => { track('home'); return <ChatWidget/> }",
    "app/profile/page.tsx": "import {track} from '../../src/telemetry'\nimport {ChatWidget} from '../../src/chat/ChatWidget'\n"
                            "export default () => { track('profile'); return <ChatWidget/> }",
    "app/settings/page.tsx": "import {track} from '../../src/telemetry'\nexport default () => { track('settings'); return <p/> }",
    "app/search/page.tsx": "import {track} from '../../src/telemetry'\nexport default () => { track('search'); return <p/> }",
    "src/telemetry/index.ts": "import {enqueue} from './queue'\nexport const track = (e) => enqueue(e)",
    "src/telemetry/queue.ts": "import {post} from '../lib/post'\nexport const enqueue = (e) => post(e)",
    "src/lib/post.ts": "export const post = (e) => e",
    "src/chat/ChatWidget.tsx": "import {ChatBubble} from '../ui/ChatBubble'\nexport const ChatWidget = () => <ChatBubble/>",
    "src/ui/ChatBubble.tsx": "export const ChatBubble = () => <div/>",
}


def feature(name, **spec):
    return yaml.safe_dump({"apiVersion": "appxray/v1alpha1", "kind": "Feature",
                           "metadata": {"name": name, "description": "x"}, "spec": spec}, sort_keys=False)


def load(tmp_path, *docs, extra=None):
    files = {**APP, **(extra or {})}
    if docs:
        files["catalog-info.yaml"] = "---\n".join(docs)
    return load_map(write_repo(tmp_path, files))


def owner(ld, path):
    names = {f.id: f.name for f in ld.fmap.features}
    return [names[i] for i in ld.fmap.used_by.get(path, [])]


def test_without_anchors_telemetry_is_shared_core_and_the_bubble_is_shared(tmp_path):
    ld = load(tmp_path)
    assert ld.fmap.marker["src/telemetry/index.ts"] == "app-wide"
    assert ld.fmap.marker["src/ui/ChatBubble.tsx"] == "few"


def test_an_anchored_folder_belongs_to_its_capability_however_many_pages_use_it(tmp_path):
    ld = load(tmp_path, feature("telemetry", type="capability", paths=["src/telemetry/"]))
    fm = ld.fmap
    for p in ("src/telemetry/index.ts", "src/telemetry/queue.ts"):
        assert owner(ld, p) == ["telemetry"] and fm.marker[p] == "feature"
    tele = next(f for f in fm.features if f.name == "telemetry")
    assert tele.pages == [] and tele.anchored == ["src/telemetry/index.ts", "src/telemetry/queue.ts"]
    assert not [f for f in run(ld) if f.level == "error"]                     # a capability needs no page


def test_a_feature_grows_from_its_anchors(tmp_path):
    """post.ts is outside the folder, but only telemetry's files lead to it: it joins telemetry. The bubble is only
    rendered by the chat widget, so it joins chat even though two pages show it."""
    ld = load(tmp_path, feature("telemetry", type="capability", paths=["src/telemetry"]),
              feature("chat", type="capability", paths=["src/chat/*"]))
    assert owner(ld, "src/lib/post.ts") == ["telemetry"]
    assert owner(ld, "src/ui/ChatBubble.tsx") == ["chat"]
    ids = {f.name: f.id for f in ld.fmap.features}
    home = next(f for f in ld.fmap.features if f.url == "/")
    assert ld.fmap.uses[home.id] == {ids["chat"]: 1, ids["telemetry"]: 1}   # the page uses the anchors, not what is behind


def test_anchors_attach_to_a_feature_that_has_pages_too(tmp_path):
    ld = load(tmp_path, feature("profile", routes=["/profile"], paths=["src/chat/"]))
    prof = next(f for f in ld.fmap.features if f.name == "profile")
    assert [s.route for s in prof.pages] == ["/profile"] and prof.anchored == ["src/chat/ChatWidget.tsx"]
    assert owner(ld, "src/ui/ChatBubble.tsx") == ["profile"]


def test_paths_from_config_work_like_the_catalog(tmp_path):
    ld = load(tmp_path, extra={".appxray/config.yaml": "features:\n  paths:\n    src/telemetry/: Telemetry\n"})
    assert owner(ld, "src/telemetry/queue.ts") == ["Telemetry"]


def test_a_page_file_is_never_anchored(tmp_path):
    ld = load(tmp_path, feature("everything", type="capability", paths=["app/"]),
              feature("telemetry", type="capability", paths=["src/telemetry/"]))
    assert ld.fmap.anchored == {"src/telemetry/index.ts": "group:telemetry", "src/telemetry/queue.ts": "group:telemetry"}
    msgs = [m for lv, r, m in ((f.level, f.rule, f.message) for f in run(ld)) if r == 4 and lv == "warning"]
    assert len(msgs) == 4 and all("everything's path app/" in m for m in msgs)
    errs = [f.message for f in run(ld) if f.level == "error"]
    assert errs == ["everything: capability matches no page and no file (app/)"]


def test_check_rules_for_paths(tmp_path):
    ld = load(tmp_path, feature("a", type="capability", paths=["src/telemetry/", "src/nope/"]),
              feature("b", type="capability", paths=["src/telemetry/queue.ts"]),
              feature("c", paths=["src/chat/"]))
    got = [(f.level, f.rule, f.message) for f in run(ld) if f.level == "error"]
    assert ("error", 5, "a: path src/nope/ matches no file (or it is git-ignored)") in got
    assert ("error", 4, "1 file under b (src/telemetry/queue.ts), a (src/telemetry/); b gets it because its path is "
                        "longest") in got
    assert ("error", 3, "c: matches no page (no routes and no pages); a feature with no page of its own is "
                        "`type: capability`") in got
    assert owner(ld, "src/telemetry/queue.ts") == ["b"]


def test_a_bad_type_is_an_error_naming_the_file(tmp_path):
    import pytest
    write_repo(tmp_path, {**APP, "catalog-info.yaml": feature("x", type="service")})
    with pytest.raises(catalog.CatalogError, match="catalog-info.yaml: feature x: `type` is 'service'"):
        catalog.load(tmp_path)


def test_folder_and_glob_matching():
    assert anchor_match("src/a", "src/a/b/c.ts") and anchor_match("src/a/", "src/a/x.ts") and anchor_match("./src/a", "src/a/x.ts")
    assert not anchor_match("src/a", "src/ab/x.ts")
    assert anchor_match("src/*/telemetry", "src/web/telemetry/x.ts") and anchor_match("src/a/**", "src/a/b/c.ts")
    assert anchor_match("src/a/x.ts", "src/a/x.ts") and not anchor_match("", "src/a/x.ts")


def test_the_draft_keeps_paths_and_type_and_reads_back_the_same(tmp_path, capsys):
    ld = load(tmp_path, feature("telemetry", type="capability", paths=["src/telemetry/"]),
              feature("profile", routes=["/profile"], paths=["src/chat/"]))
    text = catalog.draft(ld.fmap, ld.settings.value("catalog"))
    docs = {d["metadata"]["title"]: d["spec"] for d in yaml.safe_load_all(text)}
    assert docs["telemetry"] == {"type": "capability", "paths": ["src/telemetry/"]}
    assert docs["profile"]["paths"] == ["src/chat/"] and "type" not in docs["profile"]
    (tmp_path / "catalog-info.yaml").write_text(text)
    again = load_map(tmp_path)                                               # ids change (all named now); names do not
    assert {p: owner(again, p) for p in again.fmap.used_by} == {p: owner(ld, p) for p in ld.fmap.used_by}


def test_the_map_page_carries_types_paths_and_uses(tmp_path):
    ld = load(tmp_path, feature("telemetry", type="capability", paths=["src/telemetry/"]))
    d = export(ld)
    tele = next(f for f in d["features"] if f["name"] == "telemetry")
    assert tele["type"] == "capability" and tele["paths"] == ["src/telemetry/"] and tele["used_by_features"] == 4
    home = next(f for f in d["features"] if f["url"] == "/")
    assert home["uses"] == {"telemetry": 1} and home["type"] == "feature"
    assert d["anchored"] == {"src/telemetry/index.ts": "telemetry", "src/telemetry/queue.ts": "telemetry"}
    files = d["reach_files"]
    assert sorted(files[i] for i in d["anchor_reach"]["telemetry"]) == ["src/lib/post.ts", "src/telemetry/index.ts",
                                                                       "src/telemetry/queue.ts"]
    assert main(["check", str(tmp_path)]) == 0                           # no errors: a capability needs no page
