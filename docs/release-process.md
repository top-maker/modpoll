# Release process

The `v2` line releases three packages from this repository, each by pushing its own tag. The 1.x stable line is
released from `main` with release-please.

| Package | Tag | Workflow |
| --- | --- | --- |
| modpoll-wot | `modpoll-wot-v<version>` | [modpoll-wot-release.yml](../.github/workflows/modpoll-wot-release.yml) |
| modpoll | `modpoll-v2.<version>` | [modpoll-release.yml](../.github/workflows/modpoll-release.yml) |
| modsim | `modsim-v2.<version>` | [modsim-release.yml](../.github/workflows/modsim-release.yml) |

## What a release publishes

The version in the tag decides everything; there is no switch to set.

| | Preview | Stable |
| --- | --- | --- |
| GitHub release | Marked as preview, never "Latest" | Normal release; only the newest modpoll is "Latest" |
| Text | `docs/preview-notes.md` of the package; a fixed line for modpoll-wot | `docs/stable-notes.md` of the package |
| Image tags | Exact version | Exact version; `2.0`, `2` and `latest` when it is the highest stable version of that range |
| Documentation | `/v2/` | `/v2/` and the root; nothing when a newer stable version is published |

To see the plan for a tag, which need not exist yet:

```bash
mise exec -- uv run python .github/scripts/release.py plan modpoll-v2.0.0
```

It prints JSON and publishes nothing. The workflows carry out the same plan.

## Rehearsal

Before pushing a tag, rehearse the release. Give the modpoll-wot, modpoll and modsim versions, or none for 1.0.0,
2.0.0 and 2.0.0; three more versions rehearse a second set.

```bash
mise run release:rehearse 1.0.0 2.0.0 2.0.0
```

In temporary copies of the checkout it sets the versions, builds the packages, installs all three from a local index,
reads a simulated device, builds the images for this platform and assembles the documentation on a copy of
`gh-pages`. It prints what each release would publish and whether a reading error is known, which does not fail the
rehearsal. It publishes nothing: it runs without the publishing credentials of your environment and leaves the checkout
unchanged.

It needs the network and Docker, and `origin/gh-pages`. If that reference is missing, run
`git fetch origin gh-pages:refs/remotes/origin/gh-pages`. `check:full` rehearses the default stable set and a preview
set.

For a stable set it puts the release titles into `docs/stable-notes.md` and removes the preview commands from the
READMEs in the copies only, so a passing rehearsal does not mean step 1 below is done.

## Conditions for stable versions

`mise run release:conditions` checks the [conditions](../packages/modpoll-wot/CONTRACT.md#previews-stable-releases-and-support)
for the checked-out commit and publishes nothing. It exits non-zero when a condition fails or cannot be determined.
It needs the network and npm; set `GH_TOKEN` if GitHub limits anonymous requests.

An open `bug` issue that does not describe a reading error of 2.x can be excepted in
`.github/known-reading-error-exceptions.json`, for example `[{"issue": 123, "reason": "Affects 1.x only"}]`.

A stable release is refused unless:

- all conditions hold;
- all three packages have stable versions on the commit, because the documentation describes them together;
- `docs/stable-notes.md` starts with the title of this release, and the package's README has no preview commands;
- for modpoll and modsim, the pinned modpoll-wot version is on PyPI;
- the first stable version of a package differs from its last preview only in version numbers, the pins between the
  packages, `uv.lock`, the list of exceptions above and documents (`*.md`, `*.rst`, `site/`, the vocabulary page).

Before 2.0.0, the 1.x release flow on `main` must recognise stable 2.x releases. Otherwise the next 1.x release takes
`latest` and the documentation root back.

## Steps

1. In one change to `v2`, set the version of every package to release in its `pyproject.toml` (for modsim also
   `modsim/__init__.py`) and update `docs/preview-notes.md` of modpoll or modsim, which becomes the text of the GitHub
   release. For a stable version, rewrite `docs/stable-notes.md` instead (the changes since 1.x or the last stable
   version), and remove `--prerelease allow`, `--pre` and "2.x preview" from the README of each package. When modpoll-wot is released too, set its new exact version in the dependencies of modpoll and modsim and
   refresh `uv.lock` in the same change.
2. When modpoll-wot is released, push its tag first and wait until its workflow has verified the installation from PyPI.
   The other two install modpoll-wot from PyPI and fail before that. Otherwise skip this step.
3. Push the modpoll and modsim tags on the same commit. Done when every job of each release workflow has succeeded, the
   acceptance job included.

## What the workflow does

- **Gate.** `mise run check:full` runs on the tagged commit; modsim also runs the installed-wheel acceptance on Linux,
  macOS and Windows. `.github/scripts/release.py guard` then requires that the tag matches the package version, that
  the commit is on the release branch and that the gate succeeded on exactly that commit.
- **Conditions.** For a stable version, `release.py accept` checks the conditions above. A preview passes at once.
- **Publish.** The wheel and sdist go to PyPI through Trusted Publishing and to a GitHub release. modpoll and modsim
  also publish a container image for amd64 and arm64.
- **Documentation.** [docs.yml](../.github/workflows/docs.yml) builds `site/` from the tag and replaces the planned paths on
  `gh-pages`. `/1.x/` stays as it is. At the root, former 1.x pages lead to `/1.x/`. A modpoll-wot release also updates
  `/vocab/wot-modbus/`.
- **Acceptance.** The published wheel is installed from PyPI and tested without the application source; it waits up to
  ten minutes for PyPI to serve the version. For modpoll-wot, this is the registry installation check in the publish job.

## Recovery

- Tags and PyPI versions are immutable. Fix a bad release with a new version.
- When a job fails, rerun only the failed jobs. Nothing is published twice: files on PyPI, assets of the GitHub release,
  an existing image and unchanged documentation are skipped. Each job reads the published releases again, so a rerun
  after a newer release does not move `latest` or the documentation back. When PyPI holds other files for the version, the
  run fails; use the original workflow artifacts or a new version.
- To repeat the acceptance of an existing modsim tag with current tooling, run `modsim-release` manually on `v2` with
  its `tag` input. It publishes nothing.
