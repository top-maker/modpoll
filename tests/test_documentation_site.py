"""The documentation follows the kind of version it describes (site/conf.py)."""

from pathlib import Path
import re
import shutil

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("modpoll", "modsim", "modpoll-wot")


def site(tmp_path, modpoll, modsim, wot):
    """The settings of conf.py, the chosen tag and the source of the installation page for these versions."""
    (tmp_path / "site").mkdir()
    shutil.copy(ROOT / "site/conf.py", tmp_path / "site")
    shutil.copy(ROOT / "site/tested-set.toml", tmp_path / "site")
    shutil.copy(ROOT / "pyproject.toml", tmp_path)
    for name, version in zip(PACKAGES, (modpoll, modsim, wot)):
        folder = tmp_path / "packages" / name
        folder.mkdir(parents=True)
        (folder / "pyproject.toml").write_text(f'[project]\nversion = "{version}"\n')
    tags = set()
    path = tmp_path / "site/conf.py"
    conf = {"__file__": str(path), "tags": tags}
    exec(compile(path.read_text(), path, "exec"), conf)
    source = [(ROOT / "site/guide/installation.md").read_text()]
    conf["insert_versions"](None, "guide/installation", source)
    return conf, tags, source[0]


def shown(source, tag):
    """The text of a page for one tag."""
    block = re.compile(r"^(:::+)\{only\} (\w+)\n(.*?)^\1\n", re.M | re.S)
    return block.sub(lambda match: match[3] if match[2] == tag else "", source)


def test_a_preview_site(tmp_path):
    conf, tags, source = site(tmp_path, "2.0.0a16", "2.0.0a18", "0.8.0a1")
    assert tags == {"preview"}
    assert conf["html_baseurl"] == "https://top-maker.github.io/modpoll/v2/"
    assert conf["html_theme_options"]["announcement"] == (
        "This is the 2.x preview of modpoll, modsim and modpoll-wot. "
        'Stable modpoll 1.x (CSV configurations) is documented at <a href="/modpoll/1.x/">1.x</a>.'
    )
    text = shown(source, "preview")
    for command in (
        'uv tool install --prerelease allow "modpoll==2.0.0a16"',
        'uv tool install --prerelease allow "modsim==2.0.0a18"',
        'uv tool install --prerelease allow "modpoll-wot==0.8.0a1"',
        "docker run --rm topmaker/modpoll:2.0.0a16\n",
    ):
        assert command in text


def test_a_stable_site_has_no_preview_notice_and_no_preview_command(tmp_path):
    conf, tags, source = site(tmp_path, "2.0.0", "2.0.0", "1.0.0")
    assert tags == {"stable"}
    assert conf["html_baseurl"] == "https://top-maker.github.io/modpoll/"
    announcement = conf["html_theme_options"]["announcement"]
    assert "preview" not in announcement and "/modpoll/1.x/" in announcement
    text = shown(source, "stable")
    assert "uv tool install modpoll\n" in text
    assert "docker run --rm topmaker/modpoll:2.0.0\n" in text
    assert not re.search(r"--prerelease|--pre\b|preview|@", text)


def test_one_preview_makes_a_preview_site_that_names_the_stable_one(tmp_path):
    conf, tags, _ = site(tmp_path, "2.1.0a1", "2.0.0", "1.0.0")
    assert tags == {"preview"}
    announcement = conf["html_theme_options"]["announcement"]
    assert '<a href="/modpoll/">2.x</a>' in announcement


@pytest.mark.parametrize(
    "path",
    sorted((ROOT / "site").rglob("*.md"))
    + [ROOT / "packages/modpoll-wot" / name for name in ("CONTRACT.md", "profile.md")],
    ids=lambda path: path.relative_to(ROOT).as_posix(),
)
def test_no_page_shows_preview_commands_on_a_stable_site(path):
    assert "--prerelease" not in shown(path.read_text(), "stable")
