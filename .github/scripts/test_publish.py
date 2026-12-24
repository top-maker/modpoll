"""Carrying out a release plan, once and again (.github/scripts/publish.py)."""

import importlib.util
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location(
    "publish", Path(__file__).with_name("publish.py")
)
publish = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish)
release = publish.release


def plan(tag, *stable):
    return release.plan_release(
        tag, [{"tag_name": item, "created_at": "2026-12-01"} for item in stable]
    )


class Recorder:
    """Stands in for subprocess.run: records the commands, answers those that ask for something."""

    def __init__(self, **answers):
        self.answers, self.commands = answers, []

    def __call__(self, command, **options):
        for word, answer in self.answers.items():
            if word in command:
                code, stdout, stderr = answer
                return SimpleNamespace(returncode=code, stdout=stdout, stderr=stderr)
        self.commands.append(command)
        return SimpleNamespace(returncode=0, stdout="", stderr="")


NO_RELEASE = {"view": (1, "", "release not found\n")}
NO_IMAGE = {"inspect": (1, "", "ERROR: docker.io/topmaker/x:1: not found\n")}


def built(directory, item):
    for name in item.files:
        (directory / name).write_bytes(b"")
    return [str(directory / name) for name in sorted(item.files)]


@pytest.mark.parametrize(
    ("tag", "options"),
    [
        (
            "modpoll-v2.0.0a17",
            "--prerelease --latest=false|--title|Modpoll 2.0.0a17 — WoT configuration preview|"
            "--notes-file|/r/packages/modpoll/docs/preview-notes.md",
        ),
        (
            "modsim-v2.0.0a19",
            "--prerelease --latest=false|--title|Modsim 2.0.0a19|"
            "--notes-file|/r/packages/modsim/docs/preview-notes.md",
        ),
        (
            "modpoll-wot-v0.9.0a1",
            "--prerelease --latest=false|--title|modpoll-wot 0.9.0a1|"
            "--notes|See packages/modpoll-wot/CONTRACT.md and profile.md at this tag.",
        ),
        (
            "modpoll-v2.0.0",
            "--latest=true|--title|Modpoll 2.0.0|"
            "--notes-file|/r/packages/modpoll/docs/stable-notes.md",
        ),
        (
            "modsim-v2.0.0",
            "--latest=false|--title|Modsim 2.0.0|"
            "--notes-file|/r/packages/modsim/docs/stable-notes.md",
        ),
        (
            "modpoll-wot-v1.0.0",
            "--latest=false|--title|modpoll-wot 1.0.0|"
            "--notes-file|/r/packages/modpoll-wot/docs/stable-notes.md",
        ),
    ],
)
def test_the_github_release_gets_its_marks_title_notes_and_files(
    tmp_path, tag, options
):
    item = plan(tag)
    files = built(tmp_path, item)
    run = Recorder(**NO_RELEASE)
    publish.github_release(item, tmp_path, root="/r", run=run)
    marks, *rest = options.split("|")
    assert run.commands == [
        ["gh", "release", "create", tag, "--verify-tag", *marks.split(), *rest],
        ["gh", "release", "upload", tag, *files, "--clobber"],
    ]


def test_a_repeated_github_step_uploads_only_missing_files(tmp_path):
    item = plan("modpoll-v2.0.0")
    wheel, sdist = built(tmp_path, item)
    assets = [
        {"name": Path(wheel).name, "state": "uploaded"},
        {"name": Path(sdist).name, "state": "starter"},
    ]
    run = Recorder(view=(0, json.dumps({"assets": assets}), ""))
    publish.github_release(item, tmp_path, run=run)
    assert run.commands == [
        ["gh", "release", "upload", item.tag, sdist, "--clobber"],
    ]
    assets[1]["state"] = "uploaded"
    run = Recorder(view=(0, json.dumps({"assets": assets}), ""))
    publish.github_release(item, tmp_path, run=run)
    assert run.commands == []


def test_only_a_missing_release_or_image_is_created(tmp_path):
    # Any other failure, such as a lost connection, must not publish over what exists.
    item = plan("modpoll-v2.0.0")
    built(tmp_path, item)
    run = Recorder(view=(1, "", "HTTP 502"), inspect=(1, "", "no such host"))
    with pytest.raises(RuntimeError, match="502"):
        publish.github_release(item, tmp_path, run=run)
    with pytest.raises(RuntimeError, match="no such host"):
        publish.publish_image(item, "topmaker/modpoll", run=run)
    assert run.commands == []


def image_commands(tag, *stable, **answers):
    item = plan(tag, *stable)
    run = Recorder(**answers)
    publish.publish_image(item, f"topmaker/{item.package}", root="/r", run=run)
    return run.commands


def build(package, *options):
    return [
        *("docker", "buildx", "build", "-f", f"/r/packages/{package}/Dockerfile"),
        *options,
        "/r",
    ]


BOTH = ("--platform", "linux/amd64,linux/arm64")


def test_a_preview_publishes_one_image_tag():
    assert image_commands("modsim-v2.0.0a19", "modsim-v2.0.0", **NO_IMAGE) == [
        build("modsim", *BOTH, "-t", "topmaker/modsim:2.0.0a19", "--push")
    ]
    version = {"run": (0, "v2.0.0a17\n", "")}
    assert image_commands("modpoll-v2.0.0a17", **NO_IMAGE, **version) == [
        build("modpoll", "--load", "--platform", "linux/amd64", "-t", "modpoll-smoke"),
        build("modpoll", *BOTH, "-t", "topmaker/modpoll:2.0.0a17", "--push"),
    ]


def test_a_stable_image_moves_the_planned_tags():
    aliases = ["docker", "buildx", "imagetools", "create"]
    for alias in ("2.0", "2", "latest"):
        aliases += ["-t", f"topmaker/modsim:{alias}"]
    aliases.append("topmaker/modsim:2.0.0")
    first = image_commands("modsim-v2.0.0", **NO_IMAGE)
    assert first == [
        build("modsim", *BOTH, "-t", "topmaker/modsim:2.0.0", "--push"),
        aliases,
    ]
    # Repeated: the image is not built again.
    exists = {"inspect": (0, "Name: x", "")}
    assert image_commands("modsim-v2.0.0", **exists) == [aliases]
    # Repeated after a newer version: nothing moves back.
    assert image_commands("modsim-v2.0.0", "modsim-v2.0.1", **exists) == []


def test_an_image_with_another_version_is_not_published():
    with pytest.raises(ValueError, match="does not print v2.0.0"):
        image_commands("modpoll-v2.0.0", **NO_IMAGE, run=(0, "v1.6.2\n", ""))


OLDER = ("index", "configure", "usage", "search", "nested/page")


def write(root, files):
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


@pytest.fixture
def pages(tmp_path):
    """A gh-pages tree as the 1.x release flow leaves it: 1.x at the root and at /1.x/."""
    root = tmp_path / "pages"
    write(root, {f"{name}.html": f"1.x {name}" for name in OLDER})
    write(root, {f"1.x/{name}.html": f"1.x {name}" for name in OLDER})
    write(root, {".nojekyll": "", "_static/theme.css": "1.x", "v2/old.html": "a1"})
    write(root, {"vocab/wot-modbus/contract-0.1.txt": "0.1"})
    return root


@pytest.fixture
def html(tmp_path):
    root = tmp_path / "html"
    write(
        root,
        {
            "index.html": "2.x index",
            "search.html": "2.x search",
            "guide/usage.html": "2.x usage",
            # sphinx-reredirects: usage moved to guide/ below /v2/.
            "usage.html": '<meta http-equiv="refresh" content="0; url=guide/usage.html" />',
            "_static/furo.css": "2.x",
        },
    )
    return root


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "source"
    package = "packages/modpoll-wot"
    write(
        root,
        {
            f"{package}/vocab/wot-modbus/index.html": "vocabulary",
            f"{package}/modpoll_wot/schemas/acquisition-1.0.json": "{}",
            f"{package}/profile.md": "profile",
        },
    )
    return root


def tree(root):
    return {
        path.relative_to(root).as_posix(): path.read_text()
        for path in root.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }


def below(files, prefix):
    return {
        name[len(prefix) :]: text
        for name, text in files.items()
        if name.startswith(prefix)
    }


def test_a_preview_replaces_v2_only(pages, html):
    before = tree(pages)
    publish.assemble_docs(html, pages, plan("modpoll-v2.0.0a17").docs_paths)
    after = tree(pages)
    assert below(after, "v2/") == tree(html)
    assert {k: v for k, v in after.items() if not k.startswith("v2/")} == {
        k: v for k, v in before.items() if not k.startswith("v2/")
    }


def test_a_stable_version_takes_the_root_and_leads_former_pages_to_1x(
    pages, html, source
):
    before = tree(pages)
    paths = plan("modpoll-wot-v1.0.0").docs_paths
    publish.assemble_docs(html, pages, paths, publish.vocabulary_files(source))
    after = tree(pages)
    assert below(after, "v2/") == tree(html)
    assert below(after, "1.x/") == below(before, "1.x/")
    assert below(after, "vocab/wot-modbus/") == {
        "contract-0.1.txt": "0.1",
        "contract-1.0.txt": "profile",
        "acquisition-1.0.json": "{}",
        "index.html": "vocabulary",
    }
    root = {
        name: text
        for name, text in after.items()
        if not name.startswith(("v2/", "1.x/", "vocab/"))
    }
    assert root.keys() == {
        ".nojekyll",
        "index.html",
        "search.html",
        "guide/usage.html",
        "_static/furo.css",
        "configure.html",
        "usage.html",
        "nested/page.html",
    }
    assert root["index.html"] == "2.x index"
    for name, target in (
        ("configure.html", "1.x/configure.html"),
        ("usage.html", "1.x/usage.html"),
        ("nested/page.html", "../1.x/nested/page.html"),
    ):
        assert f'url={target}"' in root[name]
        assert f'"{target}" + window.location.hash' in root[name]
        assert (pages / name).parent.joinpath(target).is_file()
    # Publishing the same site again changes nothing.
    publish.assemble_docs(html, pages, paths, publish.vocabulary_files(source))
    assert tree(pages) == after


def git(root, *arguments):
    return subprocess.run(
        ["git", "-C", str(root), *arguments], check=True, stdout=subprocess.PIPE
    ).stdout.decode()


def test_docs_are_pushed_once_and_on_top_of_a_concurrent_push(
    tmp_path, pages, html, source
):
    def commit(root):
        git(root, "config", "user.name", "t")
        git(root, "config", "user.email", "t@example.com")
        git(root, "add", "-A")
        git(root, "commit", "-qm", "other")

    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(pages, "init", "-q", "-b", "gh-pages")
    commit(pages)
    git(pages, "remote", "add", "origin", str(remote))
    git(pages, "push", "-q", "origin", "gh-pages")
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", "-b", "gh-pages", str(remote), str(other))

    raced = []

    def run(command, **options):
        if "push" in command and not raced:
            raced.append(True)
            write(other, {"1.x/new.html": "1.x new"})
            commit(other)
            git(other, "push", "-q", "origin", "gh-pages")
        return subprocess.run(command, stderr=subprocess.DEVNULL, **options)

    def go(tag, *stable):
        publish.publish_docs(
            plan(tag, *stable), html, pages, source, run=run, sleep=lambda _: None
        )
        return git(remote, "rev-parse", "gh-pages"), git(
            remote, "log", "-1", "--format=%s", "gh-pages"
        ).strip()

    first, subject = go("modpoll-v2.0.0")
    assert subject == "docs: publish from modpoll-v2.0.0"
    names = git(remote, "ls-tree", "-r", "--name-only", "gh-pages").splitlines()
    assert {"1.x/new.html", "v2/index.html", "guide/usage.html"} <= set(names)
    assert go("modpoll-v2.0.0")[0] == first
    write(html, {"index.html": "older"})
    assert go("modpoll-v2.0.0", "modpoll-v2.0.1")[0] == first
