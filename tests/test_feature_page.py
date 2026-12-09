"""`appxray list` writes one self-contained HTML page of the feature map."""
import re
import subprocess

from appxray.cli import main
from appxray.features import load_map
from appxray.feature_page import render

APP = {
    "package.json": '{"dependencies": {"next": "*", "react": "*"}}',
    "app/layout.tsx": "import {Chrome} from '../src/Chrome'\nexport default () => <Chrome/>",
    "src/Chrome.tsx": "export const Chrome = () => <nav>chrome</nav>",
    "app/page.tsx": "import {Feed} from '../src/Feed'\nimport {Btn} from '../src/Btn'\nexport default () => <><Feed/><Btn/></>",
    "src/Feed.tsx": "import {feedHelper} from './feedHelper'\n"
                    "export const Feed = () => <h2 aria-label=\"<script>alert(1)</script>\">{feedHelper}</h2>",
    "src/feedHelper.ts": "export const feedHelper = 1",
    "app/settings/page.tsx": "import {Btn} from '../../src/Btn'\nimport {Two} from '../../src/Two'\nexport default () => <><Btn/><Two/></>",
    "app/settings/account/page.tsx": "import {Btn} from '../../../src/Btn'\nimport {Two} from '../../../src/Two'\nexport default () => <><Btn/><Two/></>",
    "app/profile/page.tsx": "import {Btn} from '../../src/Btn'\nimport {Two} from '../../src/Two'\nexport default () => <><Btn/><Two/></>",
    "app/search/page.tsx": "import {Btn} from '../../src/Btn'\nexport default () => <Btn/>",
    "app/about/page.tsx": "import {Btn} from '../../src/Btn'\nexport default () => <Btn/>",
    "src/Btn.tsx": "export const Btn = () => <button/>",
    "src/Two.tsx": "export const Two = () => <p/>",
    "src/Orphan.ts": "export const orphan = 1",
}


def build(tmp_path, rename=None):
    for p, s in APP.items():
        f = tmp_path / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(s)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path)
    cfg = None
    if rename:
        cfg = tmp_path / "cfg.toml"
        cfg.write_text("[features]\nrename = {" + ", ".join(f'"{k}" = "{v}"' for k, v in rename.items()) + "}\n")
    return load_map(tmp_path, cfg)


def test_page_has_every_feature_and_every_marker_list(tmp_path):
    ld = build(tmp_path)
    fm = ld.fmap
    page = render(ld)
    ids = {f.id for f in fm.features}
    assert ids == {"/", "/settings", "/profile", "/search", "/about"}                         # precondition
    assert {fm.marker[f] for f in ("src/Feed.tsx", "src/Two.tsx", "src/Btn.tsx", "src/Chrome.tsx", "src/Orphan.ts")} == \
        {"feature", "few", "app-wide", "shell", "not found"}                                  # precondition: all five markers occur
    for f in fm.features:
        assert f">{f.name}<" in page or f.name in page
    for heading in ("Files used by 2-3 features", "Files used by 4 or more features", "Shell", "Not found"):
        assert heading in page
    assert "src/Feed.tsx" in page and "src/feedHelper.ts" in page                              # a feature's own files
    assert "src/Two.tsx" in page and "settings" in page and "profile" in page                  # a few-file lists the features that use it
    few = page[page.index("Files used by 2-3 features"):]
    assert re.search(r"src/Two\.tsx.{0,300}settings", few, re.S)
    assert "src/Btn.tsx" in page and "src/Chrome.tsx" in page and "src/Orphan.ts" in page
    assert "<details" in page and 'type="search"' in page


def test_text_is_escaped_and_the_only_script_is_the_pages_own(tmp_path):
    ld = build(tmp_path, rename={"settings": "<script>alert(3)</script>"})
    page = render(ld)
    assert "<script>alert" not in page and "&lt;script&gt;alert(3)&lt;/script&gt;" in page
    assert len(re.findall(r"<script\b", page)) == 1                                           # the search box script
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page                                      # a UI string from the code (a section name)


def test_nothing_is_loaded_from_the_network(tmp_path):
    page = render(build(tmp_path))
    assert "://" not in page and "//cdn" not in page
    assert not re.search(r"<(link|img|iframe|object|embed)\b", page) and not re.search(r"@import|url\(", page)
    assert not re.search(r"<script[^>]*\bsrc=", page)


def test_square_corners_no_shadows(tmp_path):
    page = render(build(tmp_path))
    assert not re.search(r"box-shadow|text-shadow|drop-shadow", page)
    assert all(m.strip() in ("0", "0px") for m in re.findall(r"border-radius\s*:\s*([^;}]+)", page))


def test_every_number_has_a_one_line_definition_above_it(tmp_path):
    page = render(build(tmp_path))
    blocks = re.split(r"(?=<section\b)", page)[1:]
    with_numbers = [b for b in blocks if 'class="n"' in b]
    assert with_numbers                                                                       # precondition
    for b in with_numbers:
        assert b.index('class="def"') < b.index('class="n"'), b[:200]


def test_similarity_grouping_is_announced(tmp_path):
    files = {"package.json": '{"dependencies": {"@react-navigation/native": "*"}}',
             "src/A.tsx": "export const A = () => <p/>", "src/B.tsx": "export const B = () => <p/>",
             "src/Nav.tsx": "import {A} from './A'\nimport {B} from './B'\nimport {Stack} from './stack'\n"
                            "export const Nav = () => <><Stack.Screen name='A' component={A}/><Stack.Screen name='B' component={B}/></>",
             "src/stack.ts": "export const Stack = {Screen: 1}"}
    for p, s in files.items():
        (tmp_path / p).parent.mkdir(parents=True, exist_ok=True); (tmp_path / p).write_text(s)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path); subprocess.run(["git", "add", "-A"], cwd=tmp_path)
    ld = load_map(tmp_path)
    assert ld.fmap.grouping == "similarity"
    assert "no URLs" in render(ld)


def test_appxray_list_writes_one_file_and_prints_its_path(tmp_path, capsys):
    build(tmp_path)
    out = tmp_path / "out" / "map.html"
    assert main(["list", str(tmp_path), "-o", str(out)]) in (0, None)
    assert out.is_file() and out.read_text().startswith("<!doctype html>")
    assert str(out) in capsys.readouterr().out
