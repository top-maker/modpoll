"""Sphinx configuration for the modpoll, modsim and modpoll-wot documentation site (DOC-02).

The versions of the three packages decide whether this is the site of a preview or of stable versions. In the pages,
`@modpoll-version@` stands for the version of modpoll, and `{only} preview` and `{only} stable` choose the text.
The quickstart pages use the tested set of tested-set.toml instead (`@tested-modpoll@`, `@catalog-commit@`).
"""

from pathlib import Path
import re
import tomllib

root = Path(__file__).resolve().parents[1]


def read_toml(name):
    return tomllib.loads((root / name).read_text(encoding="utf-8"))


versions = {
    name: read_toml(f"packages/{name}/pyproject.toml")["project"]["version"]
    for name in ("modpoll", "modsim", "modpoll-wot")
}
tested = read_toml("site/tested-set.toml")
preview = any(re.search("[a-z]", version) for version in versions.values())
tags.add("preview" if preview else "stable")  # noqa: F821 # defined by Sphinx

base_url = "https://top-maker.github.io/modpoll/"
older = "(CSV configurations) is documented at <a href=\"/modpoll/1.x/\">1.x</a>."
if not preview:
    announcement = f"modpoll 1.x {older}"
elif versions["modpoll"].startswith("2.0.0"):
    announcement = (
        "This is the 2.x preview of modpoll, modsim and modpoll-wot. "
        f"Stable modpoll 1.x {older}"
    )
else:
    announcement = (
        "This is a preview of modpoll, modsim and modpoll-wot. "
        'The stable versions are documented at <a href="/modpoll/">2.x</a>, '
        'modpoll 1.x (CSV configurations) at <a href="/modpoll/1.x/">1.x</a>.'
    )
project = "modpoll"
author = "Ying Shaodong"
copyright = "2021-2026, Ying Shaodong"

extensions = ["myst_parser", "sphinxarg.ext", "sphinx_reredirects"]
myst_enable_extensions = ["colon_fence", "deflist"]
myst_heading_anchors = 3

exclude_patterns = ["_build"]
# Command-line help keeps its literal "--option" text.
smartquotes = False

# Pages of the earlier /v2/ site, linked from published release notes. At the root these names lead to 1.x
# (.github/scripts/publish.py).
redirects = {
    "installation": "guide/installation.html",
    "quickstart": "guide/quickstart.html",
    "usage": "guide/read-a-device.html",
    "configure": "reference/modpoll/configuration.html",
    "csv-migration": "guide/migrate-from-v1-csv.html",
    "v1-compatibility": "reference/modpoll/v1-compatibility.html",
    "changelog": "reference/modpoll/changelog.html",
}

html_theme = "furo"
html_title = "modpoll, modsim and modpoll-wot"
html_copy_source = False
# A stable site is published at the root and at /v2/; search engines should list the root.
html_baseurl = f"{base_url}v2/" if preview else base_url
html_theme_options = {
    "source_repository": "https://github.com/top-maker/modpoll/",
    "source_branch": read_toml("pyproject.toml")["tool"]["release"]["branch"],
    "source_directory": "site/",
    "announcement": announcement,
}

linkcheck_ignore = [
    # Placeholders and local addresses in examples.
    r"https?://(127\.0\.0\.1|localhost)",
    # Historical modsim changelog entries compare against tags that were never created.
    r"https://github\.com/top-maker/modsim/compare/v0\.(3\.4|4\.0)\.\.\.",
]


def insert_versions(app, docname, source):
    for name, version in versions.items():
        source[0] = source[0].replace(f"@{name}-version@", version)
    for token, name in (("tested-modpoll", "modpoll"), ("tested-modsim", "modsim"), ("catalog-commit", "catalog")):
        source[0] = source[0].replace(f"@{token}@", tested[name])


def setup(app):
    app.connect("source-read", insert_versions)
