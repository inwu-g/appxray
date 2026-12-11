"""`appxray diff`: the map at a base ref against the working tree or a head ref, matched by feature name."""
import subprocess

from appxray import diff as D
from appxray.cli import main
from fixtures.apps import write_repo
from test_feature_page import APP


def commit(r, msg):
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", msg], cwd=r, check=True)


def repo_with_change(tmp_path):
    """Base: the APP fixture. Change: a new /billing page with its own file, and settings starts using Feed."""
    r = write_repo(tmp_path, APP)
    commit(r, "base")
    (r / "app/billing").mkdir(parents=True)
    (r / "app/billing/page.tsx").write_text("import {Invoice} from '../../src/Invoice'\nexport default () => <Invoice/>")
    (r / "src/Invoice.tsx").write_text("export const Invoice = () => <p/>")
    (r / "app/settings/page.tsx").write_text("import {Btn} from '../../src/Btn'\nimport {Two} from '../../src/Two'\n"
                                             "import {Feed} from '../../src/Feed'\nexport default () => <><Btn/><Two/><Feed/></>")
    subprocess.run(["git", "add", "-A"], cwd=r, check=True)
    return r


def test_compare_names_what_moved(tmp_path):
    r = repo_with_change(tmp_path)
    base, head = D.map_at(r, "HEAD"), D.map_at(r, None)
    d = D.compare(base.data, head.data)
    F = d["features"]
    assert F["billing"] == {"status": "added", "pages_added": ["app/billing/page.tsx"], "pages_removed": [],
                            "files_added": ["app/billing/page.tsx", "src/Invoice.tsx"], "files_removed": []}
    assert F["settings"]["status"] == "changed" and "src/Feed.tsx" in F["settings"]["files_added"]
    assert F["about"]["status"] == "same"
    moved = {m["file"]: (m["before"], m["after"]) for m in d["moved"]}
    assert moved["src/Feed.tsx"] == (["Home"], ["Home", "settings"])          # Feed was Home's own, now shared with settings
    assert base.commit and head.ref == "working tree"


def test_a_file_that_becomes_shared_core_is_not_counted_for_every_feature():
    feats = [{"name": n, "pages": [{"file": f"{n}.tsx"}]} for n in "abcde"]
    base = {"features": feats, "used_by": {"x.ts": ["a"]}}
    head = {"features": feats, "used_by": {"x.ts": ["a", "b", "c", "d", "e"]}}
    d = D.compare(base, head)
    assert all(f["status"] == "same" for f in d["features"].values())
    assert d["became_core"] == ["x.ts"] and d["moved"][0]["after"] == ["a", "b", "c", "d", "e"]


def test_diff_command_prints_markdown_and_writes_a_marked_page(tmp_path, capsys):
    r = repo_with_change(tmp_path)
    assert main(["diff", str(r), "--base", "HEAD", "--markdown"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("### appxray diff: HEAD (") and "→ working tree" in out
    assert "| + | **billing** (added) |" in out and "| ~ | **settings** (changed) |" in out
    page = (r / ".appxray/out/diff.html").read_text()
    assert '"diff":' in page and '"status":"added"' in page.replace(" ", "")
    assert subprocess.run(["git", "worktree", "list"], cwd=r, capture_output=True, text=True).stdout.count("\n") == 1


def test_two_refs_and_a_bad_ref(tmp_path, capsys):
    r = repo_with_change(tmp_path)
    commit(r, "change")
    assert main(["diff", str(r), "--base", "HEAD~1", "--head", "HEAD"]) == 0
    assert "1 feature added" in capsys.readouterr().out
    assert main(["diff", str(r), "--base", "no-such-ref"]) == 2
    assert "git failed" in capsys.readouterr().err
