# modpoll, modsim and modpoll-wot

<!-- topmaker-rules:begin -->
## TopMaker rules（TopMaker 通用规则）

These rules bind people and coding agents alike. Repo rules below take precedence over this part, and this file takes precedence over `CODING_STANDARDS.md`. When the task or its tooling prescribes a different integration flow (for example an integration branch), follow that flow.

### Branches and commits（分支与提交）

- The base branch is the one named first in Repo rules. Create feature branches from the base branch and merge them back into it.
- Never commit to or push `main` directly. The base branch reaches `main` only through a pull request merged with "Rebase and merge". If `main` has commits the base branch lacks, rebase the base branch onto the latest `main` first. Tidy up commits locally before opening the pull request.
- Before a change goes to `main`, review the whole diff against `main` using `CODING_STANDARDS.md` and what the originating issue or spec asked for, and resolve the findings before opening the pull request.
- Commit each complete feature with a Conventional Commits message. Do not push unless the task authorizes it.
- Once a change passes the ordinary-work checks in “Checks”, fast-forward it into the base branch locally (when that is not possible, merge the latest base branch in and rerun them), then delete the feature branch or worktree, unless a review or pull request was asked for.
- Before opening a pull request: no secrets, no unrelated dirty files, and the ordinary-work checks in “Checks” pass.

### Checks（检查时机）

This section is the only complete statement of which check runs when; `CODING_STANDARDS.md` defines what each task contains. It replaces any older wording that conflicts with it.

| When | What runs |
| --- | --- |
| Commit | the local hook runs `check` |
| Ordinary work: commit, pull request to the base branch, merge into the base branch | `check` and the tests related to the change (`mise run test <path>`); not the full tests and not `check:full` |
| Push to the base branch | no CI |
| Pull request to the base branch | CI runs `check` (guards external pull requests) |
| Before the base branch reaches `main`, before a release tag, before a production deploy or apply | `check:full` on the commit that ships |

- `check:full` is dispatched on its own, not as part of ordinary work. One passing run on a commit satisfies all three gates, so it is not run again on that commit.
- Where CI runs it (the required status check of a pull request from the base branch to `main`, or a release workflow before it publishes), that run is the run; do not repeat it by hand. Without such CI, run it locally.
- A repository without `main`, or one that deploys straight from the base branch, gates at the production deploy or apply. Test environments do not require `check:full`.
- Dispatch instructions and ticket acceptance criteria must not demand stricter checks than this section.
- A failing or timed-out `check` is never bypassed with `--no-verify`: fix the cause.
- Start checks and tests through the repository's own mise tasks. After a failure, fix it and rerun only the failed test files; a `check:full` with failed tests passes its gate on the fixed commit when the rest of that run finished and passed, whatever it did not run has been run, and `check` and the failed files pass. Where CI runs `check:full`, only a passing CI run counts.

### Tests（测试要求）

- Test the key flows and the rules that must never be broken through their real entry points, above all the failure cases; each test can name the incident it prevents. Do not test implementation details, fixed wording or a particular user's data.
- Use your own code and database for real and replace only external services; assert the specific error code, state or outgoing request, not merely that something fails.
- When adding a test for a core rule, break the code it covers once, see the test turn red, and restore it.
- Tier tests by content; `check` has no time limit: every core rule, those of security, compliance and secret handling included, has at least one test in `check`; variants, edge cases and operational features go into `check:full`. A `check` over one minute is only a prompt to see whether tests sit in the wrong tier.

### Checkouts（检出）

- A checkout has one writer at a time, and a person counts as one. A checkout that is not on the base branch or has uncommitted changes is in use: work in a separate worktree instead, and do not switch its branch or stash its changes.
- When the main checkout is on the base branch, is clean and you are its only writer, work there on a feature branch and switch back to the base branch afterwards. Also use a worktree when parallel work in the repository is requested, or when the task will occupy the checkout for a long time (long tests, waiting for a person).
- Each worktree prepares its own ignored local material (dependencies, environment files, local state). Never link mutable directories or files such as `node_modules`, `.venv`, `.env`, `.env.bak`, `.env.hash`, local state or trust records from another checkout; share only content-addressed package caches. Checks that depend on such material run in the checkout under test, not in another one.
- While more than one checkout is in use, do not use `git stash` (the stash is shared by all checkouts); park work in a WIP commit.

### Discipline（纪律）

- Aim at the spec and its acceptance criteria, and follow the repository's existing patterns; overall design quality is enforced at review time with `CODING_STANDARDS.md`, not at every step.
- Agents can run `secrets:decrypt` or `setup` to write plaintext secrets to their ignored paths and run tasks that read them; plaintext never enters the agent's context. Do not `cat`, `grep`, print, copy or quote plaintext, and do not let command output contain secret values. When checking, use tasks that compare only non-secret properties such as key names.
- Make only the requested change. Check the working tree before editing; do not refactor, reformat or clean up unrelated code, and keep unrelated changes out of commits.
- Read the nearby code, documents and scripts before editing. Code and native configuration are the source of truth for behaviour and environment parameters, and runbooks for operating procedures; a plan only states intent. When these conflict, stop and report instead of improvising commands. Confirm the target environment and its configuration before running anything.
- Never commit secrets, tokens, `.env` files or temporary debug files. If a credential is exposed, rotate it and report it at once.
- Diagnose from an observable failure, and deliver the root cause, the change and the verification you actually ran. Do not present documentation, inference or checks you did not run as verification. Keep one-off reports, logs and screenshots in a temporary location and delete them when the task ends.
- When these rules conflict with each other or with the task, stop and report; do not reconcile them yourself.
<!-- topmaker-rules:end -->

---

## Repo rules（本仓规则）

- Base branch: `v2`.
- Commit subjects are Conventional Commits headers (`feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`, `chore`, `revert`). `check:full` checks every non-merge commit of `main..HEAD` (`scripts/check_commit_messages.py`) after the starting commit `MODPOLL_COMMIT_FORMAT_SINCE` in `mise.toml`; history pushed before that commit is left as it is.
- `mise run check` is the fast core gate, offline after `mise run deps` and within a minute: lockfile, ruff lint, `ruff format --check` on `packages/modpoll` and `packages/modsim`, `scripts/check_files.py` (JSON, TOML and YAML parse, no CRLF, no case conflicts, no tracked PDF anywhere) and `git diff --check` on the same paths, mypy, deptry, the generated TD, a gitleaks scan of the files git does not ignore, the Compose configs, and the core tests: the repository tests, modpoll and modsim without the `integration` marker, modpoll-wot, and its shared vectors in the JavaScript checker (`wot:js`). `.githooks/pre-commit` runs it on every commit.
- `mise run check:full` is the release gate: `check`, then the full `test`, `check:history` (the full-history secret scan), the commit subjects, `wot:check` with `wot:consumer` and `wot:matrix`, `wot:js-schemas`, `modpoll:tox`, `modsim:tox`, `modsim:replay`, `modsim:catalog-interop`, `modsim:client-example`, `modpoll:interop`, `integration:test`, `offline:test`, `release:rehearse` (for a stable and a preview set), `docs:build` and `docs:links`. It needs the network, Docker and npm, and a task names a missing prerequisite instead of skipping it. `offline:test` installs the three wheels in a Docker image and uses them in a container with no network but loopback (`scripts/offline_check.py`); it first runs the same check with a network and requires it to fail.
- CI (`.github/workflows/check.yml`) runs `check` on pull requests to `v2` and `check:full` on pull requests to `main`; pushes run no checks. A release workflow starts only from its package's release tag (`modsim-release.yml` can also be run by hand to validate an existing tag without publishing), so pushing a change to a workflow file publishes nothing. Each release workflow first runs `check:full` on the tagged commit as its release gate (it calls `check.yml`), and `.github/scripts/release.py guard` lets the publish job continue only when that gate succeeded on the commit. The installed-wheel `single-device` acceptance of modsim on Linux, macOS and Windows cannot run in a local mise task: it runs only in CI, on pull requests to `main` and in modsim's release gate (`modsim-acceptance.yml`).
- `mise run test` runs every suite in full; `mise run test <path>... [pytest options]` runs only those tests, a path under `packages/<package>/` in that package's directory.
- Allowlist a gitleaks false positive in `.gitleaks.toml` by its fingerprint only.
- This repository is public: before pushing, scan the new commits with `gitleaks git --redact --no-banner --config .gitleaks.toml --log-opts=origin/v2..HEAD .`. When it or GitHub's push protection reports a finding, stop and report; never bypass it.
- Package tasks and the documentation build are described in `README.md`.

### Dependencies and setup

- `mise run deps` is the unattended, idempotent install: it syncs the locked uv workspace and, in a linked worktree, writes the ignored `.env.worktree` (see "Local Compose stacks in linked worktrees"). It is non-interactive and writes only ignored files in the checkout, so CI and new worktrees may call it.
- `mise run setup` initializes a new clone once, run by a person in a terminal; running it again is cheap. It runs `scripts/setup_clone.py`, which first checks each of two steps read-only (no file written, no tool installed) and reports a ready step as present without asking. Both steps are low-risk and run without asking: `deps` runs `mise run deps` (the check is `uv sync --check --offline` against `uv.lock`, plus `.env.worktree` in a linked worktree; when uv cannot run, `deps` runs), and `hooks` enables the tracked hooks in `.githooks` with `git config core.hooksPath .githooks` (the check reads `core.hooksPath`; the setting is in the repository's shared git config, so it covers every worktree). Replacing a different `core.hooksPath` value overwrites existing configuration, so it asks `[Y/n]` first (Enter accepts; nothing here can lose data, so no question defaults to no). The task does not use mise `depends`, so nothing runs before the script sees the terminal.
- Output starts with `== <repo>: setup ==` and shows one line per step (done, present, skipped, missing or failed, with a short result). A command's output is captured and shown only when its step fails (its last 20 lines). A declined or failed step affects only itself. The summary line is `<repo>: ` followed by the same line as in summary mode, then the missing or failed steps; the run exits non-zero when a step is missing or failed. Declining a step is a skip, not a failure, and exits 0 on its own.
- With `WS_SETUP_SUMMARY=1`, set by a caller that initializes several repositories, there is no per-step output: a confirmation question goes to stderr prefixed with the repository name, and stdout holds only a failed command's output tail and one final line of the non-zero ready, done, skipped and missing counts (in that order) followed by `missing:` and the missing step names, a failed step counted as missing and marked `(failed)`, such as `ready 2` or `done 1, missing 1, missing: deps (failed)`; with every count zero the line is `nothing to do`.
- Without a terminal on stdin, `setup` only reports: it writes nothing (no sync, git config change or other file change) and exits non-zero when a step is missing.
- Child mise commands run with `MISE_TASK_RUN_AUTO_INSTALL=false`. `setup` never runs `mise trust`; trust the checkout's configuration yourself before running it.

### Git workflow exception

This repository's base branch is `v2`, not `develop`. `main` is the 1.6.x maintenance line, and the release tooling takes the branch name from `[tool.release]` in `pyproject.toml` (`check.yml` repeats it). Create feature branches from `v2` and merge them back into `v2`; wherever the TopMaker rules say the base branch, read `v2`. Never modify or push `main` directly. This exception ends when `v2` is merged into `main`.

### Local Compose stacks in linked worktrees

Several checkouts of this repository (the main one and its linked worktrees) may run the Compose stacks at the same time. `mise run deps` first runs `uv sync --locked --all-packages --all-extras --group dev` (the `docs` group requires Python >=3.13, whereas `[tools]` pins `python = "3.12.13"`, so it stays separate), and then in a linked worktree, where `git rev-parse --git-dir` differs from `--git-common-dir`, writes the ignored `.env.worktree` with the project names `modpoll-<worktree directory name>` and `modsim-lab-<worktree directory name>` (`MODPOLL_PROJECT`, `MODSIM_LAB_PROJECT`) and the host ports `default + 10 * k` (`MODPOLL_MODSIM_PORT` 5020, `MODPOLL_MQTT_PORT` 18883, `MODSIM_LAB_PORT` 5020), where `k = 1 + (cksum of the directory name mod 99)`. `packages/modpoll/docker-compose.yml` and `packages/modsim/examples/docker-compose.yaml` read these variables; `mise run dev`, `dev:modsim` and `clean` load the file without overriding variables already set by the caller. The main checkout has no such file and keeps the defaults. Run `mise run deps` in each new linked worktree before starting a stack, and do not start it there with a bare `docker compose`. If two worktrees get the same `k`, the second port binding fails: rename one worktree, or set the variables by hand in its `.env.worktree`, which `deps` never overwrites. The modpoll and modsim lab stacks both default to host port 5020, so within one checkout run only one of them. No mise task takes a lock: the Compose build images are named per project, so nothing shared remains to serialize.
