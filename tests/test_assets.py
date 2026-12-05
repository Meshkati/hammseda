"""Content versions of the files in web/ (app/assets.py)."""
import re
import shutil
from pathlib import Path

import pytest

from app.assets import Assets

WEB = Path(__file__).resolve().parent.parent / "web"


@pytest.fixture
def web(tmp_path) -> Path:
    """A copy of web/ that a test may edit."""
    return shutil.copytree(WEB, tmp_path / "web")


def edit(path: Path, extra: str) -> None:
    path.write_text(path.read_text(encoding="utf-8") + extra, encoding="utf-8")


def version(assets: Assets, name: str) -> str:
    return assets.get(name).version


def test_editing_a_file_gives_it_a_new_version(web):
    # given
    assets = Assets(web)
    before = version(assets, "js/record.js")
    edit(web / "js/record.js", "\n// changed\n")
    # when
    assets.refresh()
    # then
    assert version(assets, "js/record.js") != before


def test_editing_a_file_keeps_the_versions_of_unrelated_files(web):
    # given
    assets = Assets(web)
    before = version(assets, "js/validate.js")
    edit(web / "js/record.js", "\n// changed\n")
    # when
    assets.refresh()
    # then
    assert version(assets, "js/validate.js") == before


def test_editing_an_imported_script_gives_its_importers_new_versions(web):
    # given: record.js imports common.js, which imports telegram.js
    assets = Assets(web)
    before = {name: version(assets, f"js/{name}") for name in ("common.js", "record.js")}
    edit(web / "js/telegram.js", "\n// changed\n")
    # when
    assets.refresh()
    # then
    assert all(version(assets, f"js/{name}") != v for name, v in before.items())


def test_page_points_at_the_new_version_after_an_edit(web):
    # given
    assets = Assets(web)
    edit(web / "css/style.css", "\n/* changed */\n")
    # when
    html = assets.page("index.html")
    # then
    assert f"/static/css/style.css?v={version(assets, 'css/style.css')}" in html


@pytest.mark.parametrize("page", ["index.html", "validate.html", "about.html"])
def test_every_static_address_in_a_page_is_versioned(page):
    # when
    html = Assets(WEB).page(page)
    # then
    refs = re.findall(r"(/static/[\w./-]+)(\?v=)?", html)
    assert refs and [ref for ref, versioned in refs if not versioned] == []
