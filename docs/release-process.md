# Release process

The `v2` line releases three packages from this repository, each by pushing its own tag. The 1.x stable line is
released from `main` with release-please.

| Package | Tag | Workflow |
| --- | --- | --- |
| modpoll-wot | `modpoll-wot-v<version>` | [modpoll-wot-release.yml](../.github/workflows/modpoll-wot-release.yml) |
| modpoll | `modpoll-v<version>`, 2.x prereleases only | [modpoll-release.yml](../.github/workflows/modpoll-release.yml) |
| modsim | `modsim-v<version>`, 2.x prereleases only | [modsim-release.yml](../.github/workflows/modsim-release.yml) |

## Conditions for stable versions

`mise run release:conditions` checks the [conditions](../packages/modpoll-wot/CONTRACT.md#previews-stable-releases-and-support)
for the checked-out commit and publishes nothing. It exits non-zero when a condition fails or cannot be determined.
It needs the network and npm; set `GH_TOKEN` if GitHub limits anonymous requests.

An open `bug` issue that does not describe a reading error of 2.x can be excepted in
`.github/known-reading-error-exceptions.json`, for example `[{"issue": 123, "reason": "Affects 1.x only"}]`.

## Steps

1. In one change to `v2`, set the version of every package to release in its `pyproject.toml` (for modsim also
   `modsim/__init__.py`) and update `docs/preview-notes.md` of modpoll or modsim, which becomes the text of the GitHub
   release. When modpoll-wot is released too, set its new exact version in the dependencies of modpoll and modsim and
   refresh `uv.lock` in the same change.
2. When modpoll-wot is released, push its tag first and wait until its workflow has verified the installation from PyPI.
   The other two install modpoll-wot from PyPI and fail before that. Otherwise skip this step.
3. Push the modpoll and modsim tags on the same commit. Done when every job of each release workflow has succeeded, the
   acceptance job included.

## What the workflow does

- **Gate.** `mise run check:full` runs on the tagged commit; modsim also runs the installed-wheel acceptance on Linux,
  macOS and Windows. `.github/scripts/release.py guard` then requires that the tag matches the package version, that
  the commit is on `v2` and that the gate succeeded on exactly that commit.
- **Publish.** The wheel and sdist go to PyPI through Trusted Publishing and to a GitHub prerelease. modpoll and modsim
  also publish a container image for amd64 and arm64 under the explicit version; stable image aliases do not move.
- **Documentation.** [docs.yml](../.github/workflows/docs.yml) builds `site/` from the tag and replaces `/v2/` only;
  the 1.x site stays as it is. A modpoll-wot release also updates `/vocab/wot-modbus/`.
- **Acceptance.** The published wheel is installed from PyPI and tested without the application source; it waits up to
  ten minutes for PyPI to serve the version. For modpoll-wot, this is the registry installation check in the publish job.

## Recovery

- Tags and PyPI versions are immutable. Fix a bad release with a new version.
- When a later job fails, rerun only the failed jobs. `release.py pypi` skips the upload when PyPI already holds
  exactly the same files, and fails when they differ; in that case use the original workflow artifacts or a new version.
- To repeat the acceptance of an existing modsim tag with current tooling, run `modsim-release` manually on `v2` with
  its `tag` input. It publishes nothing.
