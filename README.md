# modpoll, modsim and modpoll-wot

**Documentation:** <https://top-maker.github.io/modpoll/v2/>

This branch (`v2`) holds three tools that read, simulate and describe Modbus devices with W3C WoT Thing Models.
They are released separately to PyPI and share one uv workspace and one lock file.

| Package | What it does | Source |
| --- | --- | --- |
| [modpoll](https://pypi.org/project/modpoll/) | Reads Modbus TCP and RTU devices from a Thing Model, publishes to MQTT and writes verification reports | [packages/modpoll](packages/modpoll) |
| [modsim](https://pypi.org/project/modsim/) | Simulates a Modbus device from a Thing Model, over TCP or a virtual serial port | [packages/modsim](packages/modsim) |
| [modpoll-wot](https://pypi.org/project/modpoll-wot/) | The executable Thing Model profile, fingerprints and report schemas both tools share | [packages/modpoll-wot](packages/modpoll-wot) |

modpoll 1.x lives on the `main` branch. Earlier modsim and modpoll-wot history is part of this branch;
their former repositories are archived.

## Development

All tasks run from the repository root with [mise](https://mise.jdx.dev/installing-mise.html):

```bash
mise trust
mise install
mise run deps
mise run check
```

Run `mise run setup` once to install out-of-date dependencies and enable the git hooks in `.githooks` without
asking (the commit hook runs `mise run check`); running it again skips what is ready. `mise run
check` is the fast core gate (offline, within a minute); `mise run check:full` is the release gate that pull
requests to `main` run, adding the full tests, history secret scan, commit subjects, builds, Python matrices,
interop, integration and documentation (it needs the network, Docker and npm). `mise run test` runs every test
suite in full, `mise run test packages/modsim/tests/test_codec.py -k tcp` only the given tests, and `mise tasks`
lists package-scoped tasks (`modpoll:*`, `modsim:*`, `wot:*`).
Each package keeps its own tests and release notes. `integration/` runs this commit's modsim and
modpoll against each other with modpoll-wot's conformance model, over Modbus TCP and RTU on a virtual serial
port, and reads a round-trip matrix (data type × byte and word order × multiplier × boundary value) with
modpoll, pymodbus and node-wot (`uv run pytest integration` after `mise run deps`; node-wot needs
`npm ci --prefix packages/modpoll/tools/wot-interop`). A release is a tag named after the package,
for example `modsim-v2.0.0a13`, which runs that package's release workflow: it runs `check:full` on the tagged
commit and publishes only when that passes. Only a release tag publishes; pushing a change to a workflow file does
not. See the [release process](docs/release-process.md).

`mise run check:history` is the full-history secret scan, part of `check:full`.

The documentation site for all three packages is built from `site/` with Sphinx, MyST and Furo. Its dependency
group needs Python 3.13 or later:

```bash
uv sync --only-group docs --python 3.14
uv run --no-sync sphinx-build -W -b html site site/_build/html
uv run --no-sync sphinx-autobuild site site/_build/html
```

`mise run docs:build` builds it with warnings as errors and `mise run docs:links` checks its links (both part of
`check:full`). Each package release publishes it from the
release tag: a preview to `/v2/`, the newest stable version also to the root. A modpoll-wot release also publishes
`/vocab/wot-modbus/`. The versions in the three `pyproject.toml` files decide whether the site shows the commands and the
notice of a preview; pages use `{only} preview`, `{only} stable` and `@modpoll-version@` for that (`site/conf.py`).

### Quickstart pages

The pages `site/guide/quickstart*.md` use a tested set, `site/tested-set.toml`: one published modpoll, one published
modsim and one [open-modbus-catalog](https://github.com/top-maker/open-modbus-catalog) commit, not the versions of
this branch. `mise run docs:quickstart` runs their commands (part of `check:full`, needs the network);
`mise run check` only verifies the marks of the code blocks, which `scripts/quickstart_pages.py` describes.

To move the set forward, change `site/tested-set.toml` and run `mise run docs:quickstart`. Change the versions and the
commit together: a Thing Model names a profile version, and a tool refuses a profile it does not implement. Then
read the pages again, as their text may name values, options or behaviour of the old set.
