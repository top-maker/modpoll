"""Carry out the plan of a release (release.py); every step can be repeated (standard library only).

    publish.py github TAG --dist DIR         create the GitHub release and upload the files it lacks
    publish.py image TAG --image NAME        publish the container image, then move its shorter tags
    publish.py docs TAG --html DIR --pages DIR [--source DIR]
                                             replace the planned paths in a checkout of gh-pages and push it

Each command reads the existing releases again, so a job that is repeated after a newer release does not move `latest`
or the documentation back.
"""

import argparse
from html import escape
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release  # noqa: E402

# What the root of gh-pages holds besides the documentation shown there; the 1.x release flow keeps the same names.
RESERVED = {".git", ".nojekyll", "1.x", "v2", "vocab"}


def output_of(command, run, absent):
    """The output of a command, or None when it fails because the named thing does not exist."""
    result = run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if result.returncode == 0:
        return result.stdout
    if absent in result.stderr:
        return None
    raise RuntimeError(f"{' '.join(command)}: {result.stderr.strip()}")


def github_release(plan, dist, root=release.ROOT, run=subprocess.run):
    names = sorted(release.local_artifacts(dist))
    if names != sorted(plan.files):
        raise ValueError(f"expected {sorted(plan.files)}, built {names}")
    view = output_of(
        ["gh", "release", "view", plan.tag, "--json", "assets"],
        run,
        absent="release not found",
    )
    if view is None:
        command = ["gh", "release", "create", plan.tag, "--verify-tag"]
        if plan.prerelease:
            command.append("--prerelease")
        command.append(f"--latest={str(plan.latest).lower()}")
        command += ["--title", plan.title]
        if plan.notes_file:
            command += ["--notes-file", str(Path(root) / plan.notes_file)]
        else:
            command += ["--notes", plan.notes]
        run(command, check=True)
    assets = json.loads(view)["assets"] if view else []
    # An upload that broke off leaves an asset in another state, which --clobber replaces.
    uploaded = {item["name"] for item in assets if item["state"] == "uploaded"}
    missing = [str(Path(dist) / name) for name in names if name not in uploaded]
    if missing:
        run(["gh", "release", "upload", plan.tag, *missing, "--clobber"], check=True)


def check_image(image, expected, run):
    printed = run(
        ["docker", "run", "--rm", image], stdout=subprocess.PIPE, text=True, check=True
    ).stdout
    if expected not in printed.splitlines():
        raise ValueError(f"{image} does not print {expected}")


def publish_image(plan, image, root=release.ROOT, run=subprocess.run):
    package = release.PACKAGES[plan.package]
    exact, *aliases = [f"{image}:{tag}" for tag in plan.image_tags]
    expected = package.image_prints and package.image_prints.format(
        version=plan.version
    )
    # The image installs from the workspace lock, so it builds from the repository root.
    build = ["docker", "buildx", "build", "-f", f"{package.path(root)}/Dockerfile"]
    inspect = ["docker", "buildx", "imagetools", "inspect", exact]
    if output_of(inspect, run, absent=": not found") is not None:
        if expected:
            check_image(exact, expected, run)
    else:
        if expected:
            smoke = f"{plan.package}-smoke"
            run(
                [*build, "--load", "--platform", "linux/amd64", "-t", smoke, str(root)],
                check=True,
            )
            check_image(smoke, expected, run)
        platforms = "linux/amd64,linux/arm64"
        run(
            [*build, "--platform", platforms, "-t", exact, "--push", str(root)],
            check=True,
        )
    if aliases:
        tags = [part for alias in aliases for part in ("-t", alias)]
        run(["docker", "buildx", "imagetools", "create", *tags, exact], check=True)


def replace(source, target, keep=frozenset()):
    """Make `target` hold exactly the files of `source`, besides the entries to keep."""
    target.mkdir(parents=True, exist_ok=True)
    for entry in target.iterdir():
        if entry.name in keep:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    shutil.copytree(source, target, dirs_exist_ok=True)


def redirect(target):
    """A page that leads to another address and keeps the part after `#`, like those of sphinx-reredirects."""
    link = escape(target, quote=True)
    return (
        f'<!DOCTYPE html><html><head><meta charset="utf-8"><link rel="canonical" href="{link}">'
        f'<noscript><meta http-equiv="refresh" content="0; url={link}"></noscript>'
        f"<script>window.location.replace({json.dumps(target)} + window.location.hash);</script>"
        f'</head><body><a href="{link}">{link}</a></body></html>\n'
    )


def assemble_docs(html, pages, paths, vocabulary=None):
    """Put the built site at the planned paths of a gh-pages tree and leave everything else alone."""
    html, pages = Path(html), Path(pages)
    if not (html / "index.html").is_file():
        raise ValueError(f"{html} holds no built site")
    unknown = set(paths) - {"/", "/v2/", "/vocab/wot-modbus/"}
    if unknown:
        raise ValueError(f"unknown documentation paths: {sorted(unknown)}")
    if "/v2/" in paths:
        replace(html, pages / "v2")
    if "/" in paths:
        replace(html, pages, keep=RESERVED)
        # Earlier links to 1.x pages at the root. The site has redirects of its own at some of these names, for pages
        # that moved below /v2/; at the root the name always meant the 1.x page.
        older = pages / "1.x"
        for page in sorted(older.rglob("*.html")):
            name = page.relative_to(older)
            target = pages / name
            if target.is_file() and 'http-equiv="refresh"' not in target.read_text(
                encoding="utf-8"
            ):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                redirect("../" * (len(name.parts) - 1) + f"1.x/{name.as_posix()}"),
                encoding="utf-8",
            )
    if "/vocab/wot-modbus/" in paths:
        # Files of earlier contract versions are never removed.
        for source, name in vocabulary:
            target = pages / "vocab/wot-modbus" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)


def vocabulary_files(root):
    """(file, name below /vocab/wot-modbus/) for the vocabulary and the contract in a checkout."""
    package = release.PACKAGES["modpoll-wot"].path(root)
    folder = package / "vocab/wot-modbus"
    files = [
        (path, path.relative_to(folder).as_posix())
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    ]
    schema = "acquisition-1.0.json"
    return [
        *files,
        (package / "modpoll_wot/schemas" / schema, schema),
        (package / "profile.md", "contract-1.0.txt"),
    ]


def publish_docs(plan, html, pages, source, run=subprocess.run, sleep=time.sleep):
    """Commit the planned paths on top of the newest gh-pages and push; a rejected push starts over."""

    def git(*arguments, **options):
        return run(["git", "-C", str(pages), *arguments], **options)

    if not plan.docs_paths:
        print("A newer stable version is published: the documentation stays as it is")
        return
    for attempt in range(1, 6):
        git("fetch", "-q", "origin", "gh-pages", check=True)
        git("reset", "-q", "--hard", "FETCH_HEAD", check=True)
        assemble_docs(html, pages, plan.docs_paths, vocabulary_files(source))
        git("add", "-A", check=True)
        if git("diff", "--cached", "--quiet").returncode == 0:
            print("The documentation is already published")
            return
        git("commit", "-q", "-m", f"docs: publish from {plan.tag}", check=True)
        if git("push", "-q", "origin", "HEAD:gh-pages").returncode == 0:
            return
        sleep(attempt * 5)
    raise RuntimeError("gh-pages could not be updated")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    github = commands.add_parser("github")
    github.add_argument("--dist", type=Path, required=True)
    image = commands.add_parser("image")
    image.add_argument("--image", required=True, help="image name without a tag")
    docs = commands.add_parser("docs")
    docs.add_argument("--html", type=Path, required=True)
    docs.add_argument("--pages", type=Path, required=True)
    docs.add_argument("--source", type=Path, default=release.ROOT)
    for command in (github, image, docs):
        command.add_argument("tag")
    args = parser.parse_args(argv)
    plan = release.plan_release(args.tag, release.fetch_releases())
    if args.command == "github":
        github_release(plan, args.dist)
    elif args.command == "image":
        release.check_version(args.tag)
        publish_image(plan, args.image)
    else:
        publish_docs(plan, args.html, args.pages, args.source)


if __name__ == "__main__":
    sys.exit(main())
