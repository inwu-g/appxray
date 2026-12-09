"""The feature ontology: Backstage-style `catalog-info.yaml` documents of kind `Feature` name the features first;
router screens fill them; what no Feature claims falls back to URL sections, and says so."""
import pytest

from appxray import catalog, config
from appxray.cli import main
from appxray.features import load_map
from appxray.web import export
from test_feature_page import APP
from fixtures.apps import write_repo

CATALOG = """\
apiVersion: backstage.io/v1alpha1
kind: Component
metadata:
  name: web-app
spec:
  type: website
---
apiVersion: appxray/v1alpha1
kind: Feature
metadata:
  name: account
  title: Account
  description: Settings and the profile page
spec:
  routes: ["/settings", "/settings/*", "/profile"]
---
apiVersion: appxray/v1alpha1
kind: Feature
metadata:
  name: billing
spec:
  routes: ["/billing/*"]
"""


def repo(tmp_path, extra=None):
    return write_repo(tmp_path, {**APP, **(extra or {})})


def test_reads_only_feature_documents(tmp_path):
    r = repo(tmp_path, {"catalog-info.yaml": CATALOG})
    feats = catalog.load(r)
    assert [f.name for f in feats] == ["account", "billing"]                   # the Component document is ignored
    acc = feats[0]
    assert acc.title == "Account" and acc.routes == ["/settings", "/settings/*", "/profile"]
    assert acc.description == "Settings and the profile page" and acc.file == "catalog-info.yaml"
    assert feats[1].title == "billing"                                         # no title: the name is shown


def test_also_reads_the_appxray_folder_and_no_file_is_fine(tmp_path):
    r = repo(tmp_path)
    assert catalog.load(r) == []
    (r / ".appxray").mkdir()
    (r / ".appxray" / "catalog-info.yaml").write_text(CATALOG)
    assert [f.file for f in catalog.load(r)] == [".appxray/catalog-info.yaml"] * 2


def test_bad_yaml_names_the_file(tmp_path):
    r = repo(tmp_path, {"catalog-info.yaml": "kind: Feature\nmetadata: [unclosed\n"})
    with pytest.raises(catalog.CatalogError, match="catalog-info.yaml"):
        catalog.load(r)


def test_settings_take_the_catalog_then_the_users_config(tmp_path):
    r = repo(tmp_path, {"catalog-info.yaml": CATALOG,
                        ".appxray/config.toml": '[features]\ngroup = {"/about" = "Info"}\n'})
    s = config.load(r)
    assert s.value("group") == {"/settings": "Account", "/settings/*": "Account", "/profile": "Account",
                                "/billing/*": "billing", "/about": "Info"}
    assert s.source("group") == "catalog+user"


def test_catalog_features_win_and_the_rest_is_marked_fallback(tmp_path):
    r = repo(tmp_path, {"catalog-info.yaml": CATALOG})
    d = export(load_map(r))
    by = {f["name"]: f for f in d["features"]}
    assert sorted(s["route"] for s in by["Account"]["screens"]) == ["/profile", "/settings", "/settings/account"]
    assert by["Account"]["source"] == "ontology" and by["Account"]["fallback"] is False
    assert by["Account"]["description"] == "Settings and the profile page"
    assert by["Home"]["source"] == "URL section" and by["Home"]["fallback"] is True
    assert d["start"]["ontology"]["found"] is True
    assert d["start"]["ontology"]["unmatched"] == ["billing"]                  # named, but no screen matched it


def test_entry_points_from_the_catalog_become_screens_of_that_feature(tmp_path):
    extra = {"catalog-info.yaml": "kind: Feature\nmetadata: {name: tools}\nspec: {entryPoints: [src/Orphan.ts]}\n"}
    d = export(load_map(repo(tmp_path, extra)))
    tools = next(f for f in d["features"] if f["name"] == "tools")
    assert [s["file"] for s in tools["screens"]] == ["src/Orphan.ts"] and tools["source"] == "ontology"


def test_draft_catalog_round_trips_to_the_same_features(tmp_path, capsys):
    r = repo(tmp_path)
    before = sorted((f["name"], tuple(sorted(s["file"] for s in f["screens"]))) for f in export(load_map(r))["features"])
    assert main(["catalog", str(r)]) in (0, None)
    draft = r / ".appxray" / "catalog-info.draft.yaml"
    assert str(draft) in capsys.readouterr().out
    assert "review" in draft.read_text().splitlines()[0].lower()               # says it is a draft to review
    assert catalog.load(r) == []                                               # a draft is never read as the ontology
    (r / "catalog-info.yaml").write_text(draft.read_text())
    d = export(load_map(r))
    after = sorted((f["name"], tuple(sorted(s["file"] for s in f["screens"]))) for f in d["features"])
    assert after == before
    assert all(f["source"] == "ontology" for f in d["features"])
