"""What each tag publishes, and when a stable release is refused (.github/scripts/release.py)."""

from dataclasses import asdict
import importlib.util
import json
from pathlib import Path
import subprocess
import urllib.error

import pytest

spec = importlib.util.spec_from_file_location(
    "release", Path(__file__).with_name("release.py")
)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

SITE = ("/", "/v2/")
VOCABULARY = "/vocab/wot-modbus/"


def published(*tags, date="2026-12-01T00:00:00Z", **flags):
    return [
        {
            "tag_name": tag,
            "draft": False,
            "prerelease": not release.is_stable(tag.rpartition("v")[2]),
            "created_at": date,
            **flags,
        }
        for tag in tags
    ]


PREVIEWS = published(
    "v1.6.2",
    "v2.0.0a10",
    "modpoll-wot-v0.8.0a1",
    "modpoll-v2.0.0a9",
    "modpoll-v2.0.0a16",
    "modsim-v2.0.0a18",
)


def plan(tag, *releases):
    return release.plan_release(tag, [item for group in releases for item in group])


@pytest.mark.parametrize(
    "stable", [[], published("modpoll-wot-v1.0.0", "modpoll-v2.0.0", "modsim-v2.0.0")]
)
@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        (
            "modpoll-v2.0.1a1",
            {
                "files": (
                    "modpoll-2.0.1a1-py3-none-any.whl",
                    "modpoll-2.0.1a1.tar.gz",
                ),
                "title": "Modpoll 2.0.1a1 — WoT configuration preview",
                "notes_file": "packages/modpoll/docs/preview-notes.md",
                "notes": None,
                "image_tags": ("2.0.1a1",),
                "docs_paths": ("/v2/",),
            },
        ),
        (
            "modsim-v2.0.1a1",
            {
                "files": ("modsim-2.0.1a1-py3-none-any.whl", "modsim-2.0.1a1.tar.gz"),
                "title": "Modsim 2.0.1a1",
                "notes_file": "packages/modsim/docs/preview-notes.md",
                "notes": None,
                "image_tags": ("2.0.1a1",),
                "docs_paths": ("/v2/",),
            },
        ),
        (
            "modpoll-wot-v1.0.1a1",
            {
                "files": (
                    "modpoll_wot-1.0.1a1-py3-none-any.whl",
                    "modpoll_wot-1.0.1a1.tar.gz",
                ),
                "title": "modpoll-wot 1.0.1a1",
                "notes_file": None,
                "notes": "See packages/modpoll-wot/CONTRACT.md and profile.md at this tag.",
                "image_tags": (),
                "docs_paths": ("/v2/", VOCABULARY),
            },
        ),
    ],
)
def test_a_preview_moves_nothing_but_v2_before_and_after_a_stable_version(
    tag, expected, stable
):
    result = asdict(plan(tag, PREVIEWS, stable))
    assert result.pop("package") == tag.partition("-v")[0]
    assert result.pop("version") == tag.partition("-v")[2]
    assert result == {
        "tag": tag,
        "stable": False,
        "prerelease": True,
        "latest": False,
        "first_stable": False,
        "last_preview": None,
        **expected,
    }


def test_the_first_stable_versions():
    wot = plan("modpoll-wot-v1.0.0", PREVIEWS)
    modpoll = plan("modpoll-v2.0.0", PREVIEWS, published("modpoll-wot-v1.0.0"))
    modsim = plan(
        "modsim-v2.0.0", PREVIEWS, published("modpoll-wot-v1.0.0", "modpoll-v2.0.0")
    )
    for result in (wot, modpoll, modsim):
        assert (result.stable, result.prerelease) == (True, False)
    assert [item.latest for item in (wot, modpoll, modsim)] == [False, True, False]
    assert [item.title for item in (wot, modpoll, modsim)] == [
        "modpoll-wot 1.0.0",
        "Modpoll 2.0.0",
        "Modsim 2.0.0",
    ]
    assert modpoll.notes_file == "packages/modpoll/docs/stable-notes.md"
    assert wot.image_tags == ()
    assert modpoll.image_tags == modsim.image_tags == ("2.0.0", "2.0", "2", "latest")
    assert wot.docs_paths == (*SITE, VOCABULARY)
    assert modpoll.docs_paths == modsim.docs_paths == SITE
    assert [item.last_preview for item in (wot, modpoll, modsim)] == [
        "modpoll-wot-v0.8.0a1",
        "modpoll-v2.0.0a16",
        "modsim-v2.0.0a18",
    ]


@pytest.mark.parametrize(
    ("tag", "others", "image_tags", "newest"),
    [
        # A later patch and a later minor version.
        ("modpoll-v2.0.1", ["2.0.0"], ("2.0.1", "2.0", "2", "latest"), True),
        ("modpoll-v2.1.0", ["2.0.0", "2.0.1"], ("2.1.0", "2.1", "2", "latest"), True),
        ("modpoll-v2.10.0", ["2.9.0"], ("2.10.0", "2.10", "2", "latest"), True),
        # Released out of order: only what the version is the highest of moves.
        ("modpoll-v2.0.1", ["2.0.0", "2.0.2"], ("2.0.1",), False),
        ("modpoll-v2.0.1", ["2.0.0", "2.1.0"], ("2.0.1", "2.0"), False),
        # A preview, also of a higher version, is not a stable version to compare with.
        (
            "modpoll-v2.0.1",
            ["2.0.0", "2.1.0a3"],
            ("2.0.1", "2.0", "2", "latest"),
            True,
        ),
    ],
)
def test_later_stable_versions(tag, others, image_tags, newest):
    result = plan(tag, PREVIEWS, published(*(f"modpoll-v{item}" for item in others)))
    assert result.image_tags == image_tags
    assert result.latest is newest
    assert result.docs_paths == (SITE if newest else ())
    assert result.last_preview is None


def test_other_packages_drafts_and_marked_previews_do_not_count():
    others = [
        *published("modsim-v2.5.0", "modpoll-wot-v2.5.0", "v3.0.0"),
        *published("modpoll-v2.5.0", draft=True),
        *published("modpoll-v2.6.0", prerelease=True),
    ]
    assert plan("modpoll-v2.0.0", PREVIEWS, others).latest


def test_a_repeated_run_gets_the_same_plan_until_a_newer_version_is_published():
    first = plan("modpoll-v2.0.0", PREVIEWS)
    own = published("modpoll-v2.0.0")
    assert plan("modpoll-v2.0.0", PREVIEWS, own) == first
    later = plan("modpoll-v2.0.0", PREVIEWS, own, published("modpoll-v2.0.1"))
    assert later.image_tags == ("2.0.0",)
    assert later.docs_paths == ()


def test_a_stable_version_of_another_package_from_a_later_commit_keeps_the_site():
    own = published("modpoll-v2.0.0")
    same = published("modsim-v2.0.0")
    later = published("modsim-v2.0.1", date="2026-12-02T00:00:00Z")
    preview = published("modsim-v2.0.2a1", date="2026-12-03T00:00:00Z")
    assert plan("modpoll-v2.0.0", own, same, preview).docs_paths == SITE
    result = plan("modpoll-v2.0.0", own, later)
    assert result.docs_paths == ()
    assert result.image_tags == ("2.0.0", "2.0", "2", "latest")


@pytest.mark.parametrize(
    "newer", ["modpoll-v2.0.0", "modsim-v2.0.0", "modpoll-v2.0.0a17"]
)
@pytest.mark.parametrize("tag", ["modpoll-v2.0.0a16", "modpoll-wot-v0.8.0a1"])
def test_a_repeated_preview_does_not_move_newer_documentation_back(tag, newer):
    later = published(newer, date="2027-01-01T00:00:00Z")

    assert "/v2/" in plan(tag, PREVIEWS).docs_paths
    assert plan(tag, PREVIEWS, later).docs_paths == ()


def test_the_plan_command_prints_json(tmp_path, monkeypatch, capsys):
    releases = tmp_path / "releases.json"
    releases.write_text(json.dumps(PREVIEWS))
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    release.main(["plan", "modpoll-v2.0.0", "--releases", str(releases)])
    printed = json.loads(capsys.readouterr().out)
    assert printed["image_tags"] == ["2.0.0", "2.0", "2", "latest"]
    name, _, value = output.read_text().partition("=")
    assert (name, json.loads(value)) == ("plan", printed)


def git(root, *arguments):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *arguments],
        cwd=root,
        check=True,
        stdout=subprocess.DEVNULL,
    )


def write(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def write_versions(root, wot, modpoll, modsim):
    for name, version in (
        ("modpoll-wot", wot),
        ("modpoll", modpoll),
        ("modsim", modsim),
    ):
        pin = "" if name == "modpoll-wot" else f'"modpoll-wot=={wot}"'
        write(
            root,
            f"packages/{name}/pyproject.toml",
            f'[project]\nname = "{name}"\nversion = "{version}"\ndependencies = [{pin}]\n',
        )
    write(root, "packages/modsim/modsim/__init__.py", f'__version__ = "{modsim}"\n')


@pytest.fixture
def checkout(tmp_path):
    """A repository with the last preview tagged and the first stable versions committed on top."""
    git(tmp_path, "init", "-q")
    write_versions(tmp_path, "0.8.0a1", "2.0.0a16", "2.0.0a18")
    write(tmp_path, "packages/modpoll/modpoll/main.py", "print(1)\n")
    write(
        tmp_path, "packages/modpoll/README.md", "uv tool install --prerelease allow\n"
    )
    write(tmp_path, "uv.lock", "1\n")
    write(tmp_path, release.EXCEPTIONS, "[]\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "preview")
    git(tmp_path, "tag", "modpoll-v2.0.0a16")
    write_versions(tmp_path, "1.0.0", "2.0.0", "2.0.0")
    write(tmp_path, "packages/modpoll/README.md", "uv tool install modpoll\n")
    write(tmp_path, "packages/modpoll/docs/stable-notes.md", "# Modpoll 2.0.0\n")
    write(tmp_path, "site/index.md", "text\n")
    write(tmp_path, "uv.lock", "2\n")
    write(tmp_path, release.EXCEPTIONS, '[{"issue": 1, "reason": "x"}]\n')
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "stable")
    return tmp_path


FIRST = plan("modpoll-v2.0.0", PREVIEWS)


def available(url, token=None):
    assert "/modpoll-wot/1.0.0/" in url
    return {"urls": [{"filename": "x.whl", "digests": {"sha256": "0"}}]}


def unavailable(url, token=None):
    raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)


def test_versions_pins_lock_exceptions_and_documents_may_change(checkout):
    assert release.stable_problems(FIRST, checkout, fetch=available) == []


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("packages/modpoll/modpoll/main.py", "print(2)\n"),
        ("packages/modpoll/modpoll/new.py", ""),
        ("mise.toml", ""),
        (
            "packages/modsim/modsim/__init__.py",
            '__version__ = "2.0.0"\nimport os\n',
        ),
        (
            "packages/modpoll/pyproject.toml",
            '[project]\nname = "modpoll"\nversion = "2.0.0"\n'
            'dependencies = ["modpoll-wot==1.0.0", "requests"]\n',
        ),
    ],
)
def test_the_first_stable_version_refuses_any_other_change(checkout, path, text):
    write(checkout, path, text)
    git(checkout, "add", "-A")
    git(checkout, "commit", "-qm", "change")
    assert release.stable_problems(FIRST, checkout, fetch=available) == [
        f"changed since modpoll-v2.0.0a16: {path}"
    ]
    # Later versions are not compared with a preview.
    later = plan("modpoll-v2.0.1", PREVIEWS, published("modpoll-v2.0.0"))
    write(checkout, later.notes_file, "# Modpoll 2.0.1\n")
    assert release.stable_problems(later, checkout, fetch=available) == []


def test_a_first_stable_version_without_any_preview_is_refused(checkout):
    alone = plan("modpoll-v2.0.0", [])
    assert release.stable_problems(alone, checkout, fetch=available) == [
        "no preview is published to compare modpoll 2.0.0 with"
    ]


def test_modpoll_wot_must_be_stable_and_on_pypi(checkout):
    assert release.stable_problems(FIRST, checkout, fetch=unavailable) == [
        "modpoll-wot 1.0.0 is not on PyPI"
    ]
    write_versions(checkout, "1.0.0rc1", "2.0.0", "2.0.0")
    problems = release.tree_problems(FIRST, checkout)
    assert problems == [
        "modpoll-wot is still a preview: 1.0.0rc1",
        "modpoll needs a preview: modpoll-wot 1.0.0rc1",
    ]


def test_the_notes_and_the_readme_must_be_those_of_the_stable_version(checkout):
    write(checkout, FIRST.notes_file, "# Modpoll 1.9.0\n")
    write(checkout, "packages/modpoll/README.md", "uv add --prerelease allow modpoll\n")
    assert release.tree_problems(FIRST, checkout) == [
        "packages/modpoll/docs/stable-notes.md must start with: # Modpoll 2.0.0",
        "packages/modpoll/README.md still describes a preview",
    ]


def test_accept_refuses_a_stable_release_and_never_a_preview(capsys):
    def conditions(status):
        return lambda root: [release.Condition("first", status)]

    def none(plan, root):
        return []

    release.accept(FIRST, conditions=conditions("holds"), problems=none)
    for status in ("fails", "unknown"):
        with pytest.raises(ValueError, match="refused:\n  first"):
            release.accept(FIRST, conditions=conditions(status), problems=none)
    with pytest.raises(ValueError, match="refused:\n  reason"):
        release.accept(
            FIRST, conditions=conditions("holds"), problems=lambda *_: ["reason"]
        )
    release.accept(plan("modpoll-v2.0.0a17", PREVIEWS), conditions=None, problems=None)
