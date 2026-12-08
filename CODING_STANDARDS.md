# Coding standards（编码标准）

<!-- topmaker-rules:begin -->
## TopMaker rules（TopMaker 通用规则）

Review standards for code: judge whether code is well written, and improve architecture and logic starting from the overall design.

### Purpose & precedence（目的与优先级）

- **Readers**: reviewers and the agents that fix review findings. During implementation `AGENTS.md` applies and the goal is to complete the spec; this file is applied uniformly at review time.
- **Scope of view**: review looks at the effect of the whole change on the overall design. When changes that are each reasonable on their own accumulate into special cases, duplication or blurred boundaries, point out the global problem and the direction for converging, instead of nitpicking line by line.
- **Precedence**: the repository's `AGENTS.md`, including its registered exceptions > this file > the built-in code smell baseline of the review tool. Within the same file, Repo rules take precedence over TopMaker rules. What a higher level explicitly accepts is not reported by a lower level.
- **Tags**: `[硬]` (hard rule) a breach is reported as a violation; `[判断]` (judgement call) give a reasoned recommendation for the fixer to weigh. Checks the repository already enforces (linters, type checks and the like) are not reported again.
- **Applicability**: apply each section according to the shape of the project. For example, the Ansible clauses require the project to have inventories, playbooks or roles; a shared collection has no inventory and only needs to keep role defaults generic and declare variables through the input contract. File names enforced by tools and vendored upstream files are exempt from the file extension clause. Project-specific names, paths, scripts, URLs, versions and product details belong in the project's own Repo rules, not in these TopMaker rules.

### Architecture & boundaries（架构与边界）

- `[判断]` Reach the goal with elegant, simple, easy-to-understand logic; check every change against the overall design, and re-examine the global logic when boundaries or design change.
- `[判断]` Every fact has a single source: configuration, contracts, constants and rules each have one authoritative place, and everywhere else references it.
- `[判断]` Follow the repository's existing patterns and the official documentation of the libraries and frameworks in use; when there are several options, research community best practice and optimize for the current product, rather than piling up code or optimizing for hypothetical reuse.
- `[判断]` Before the product's 1.0 release, unless the user or the project rules say otherwise, new code need not stay compatible with old implementations or unreleased interfaces; delete compatibility layers, migration switches and old paths, and prefer a simple, sound architecture.

### Simplicity & abstraction（简单与抽象）

- `[判断]` Express requirements with existing mechanisms: avoid piling up special cases, switches and duplicate mechanisms for a single requirement.
- `[判断]` Before adding an abstraction, first straighten out the sources of truth, boundaries and flow, and confirm that it really reduces complexity or removes meaningful duplication; inline layers that serve only one call site or only forward.
- `[判断]` When a payload or unit is required to be "self-contained" (for example, one set of job files per application with no cross-dependencies), the duplication between them is what that decision requires and is not treated as Duplicated Code.

### Naming & domain language（命名与领域语言）

- `[判断]` Domain concepts use the terms in the repository's `GLOSSARY.md` and any glossary it declares itself bound to, with one name per concept across code, configuration and documentation; for a new concept missing from the glossary, first confirm whether it should be registered.
- `[判断]` A name says what something is and does, not how it is implemented or when it was added: change suffixes such as `v2`, `new`, `tmp` and `helper` to names that reveal meaning.
- `[判断]` Boolean and function names read as an assertion or an action (`is_retiring`, `render_inventory`), and units are written into the name or the type (`timeout_ms`).

### Contracts & data（契约与数据）

- `[硬]` Where typed contracts, shared schemas and generated types exist, use them; never hand-write payloads across layers.
- `[硬]` Modify only the source of truth and regenerate through the established process; never edit generated output or build artifacts.
- `[硬]` Follow the repository's conventions on timestamp units and types. Never mix seconds, milliseconds, strings and date objects at the same boundary; between storage and display, convert only once, at the boundary.

### Error handling（错误处理）

- `[硬]` An error is either handled where it occurs or passed up with context; an empty catch, or logging only and carrying on, needs a comment stating why it can be ignored.
- `[硬]` Scripts and tasks exit with a non-zero status on failure: shell uses `set -euo pipefail`, and pipelines do not swallow upstream failures.
- `[判断]` Validate at system boundaries (user input, external APIs, files, environment variables) and convert to internal types; internal code trusts validated data and does not defend again layer by layer.
- `[硬]` Error messages include the context needed to locate the problem (operation, target, relevant values) and never include resolved secrets.

### Testing（测试）

- `[判断]` Changes come with proportionate tests; tests observe generated files, native command output and permissions, and assert externally visible results.
- `[判断]` The same invariant across test seams is expressed by one shared assertion helper.
- `[判断]` Data transformation tests take real producer output as consumer input (for example, feed the rows written by the diff stage to the changelog/write layer); do not rely only on a hand-built single-element fixture in place of the whole chain. This is a review judgement item, not a check that can be replaced mechanically.

### Configuration & files（配置与文件）

- `[硬]` All YAML files use the `.yaml` extension; when an external tool enforces a specific file name or extension (such as `meta/runtime.yml` or `.terraform-docs.yml`), keep what it requires, but do not create synonymous files. Vendored upstream files stay in sync with upstream and are not renamed on their own.
- `[判断]` For data the project owns, prefer formats that allow comments (`.yaml` / `.toml` / `.hujson`) over plain JSON.
- `[硬]` Declare and pin tool versions in the repository's `mise.toml`, so developer machines and CI use the same configuration; when the repository previously used `.tool-versions`, delete it after migrating to `mise.toml`, to avoid two sources of versions.
- `[硬]` A project's environments are usually dev/staging/prod or dev/prod; each environment has its own env file or secret store.
- `[硬]` In example configuration such as `.env.example`, state next to each variable that has to be filled in by hand what it is for, whether it is required, and how to generate or obtain it. When short, use a generation command or a link to the third party's settings; link longer procedures to the project's manual. Leave sensitive values empty or use obvious placeholders; do not write sample passwords or secrets that look real.
- `[硬]` In dotenv files, wrap any value containing `$` (such as an htpasswd line or a bcrypt hash) in single quotes and write the raw value, without `$$` escaping; the value itself must not contain a single quote. Only single quotes are parsed literally by Compose, shell `source` and systemd `EnvironmentFile=` alike, and the SOPS dotenv round trip preserves them as well; `$$` is turned back into `$` only by Compose, while a shell expands it to the process ID.

#### Dotenv layout（dotenv 文件布局）

Applies to all dotenv files whose name starts with `.env`: `.env.example`, and each environment's plaintext and `.sops` files. The SOPS dotenv encrypt/decrypt round trip drops blank lines and preserves key order, so separation can rely only on group headers. All six rules below are `[硬]` except rule 3:

1. **No blank lines**: there are no blank lines in the file; separation relies only on group headers.
2. **Group headers**: always `# --- <group name> ---`; comments before the first group header are the file header and do not count as a group; there must be a group header before the first key.
3. **Grouping** `[判断]`: group by application or service, without further subdivision; a single-application file may group by the services it connects to (such as Database, Inngest). Keys shared by several groups go in the first group, `Common`, which is omitted when there are no shared keys; use generic group names.
4. **Explanations**: the line above a key can only be an explanatory comment or another key, the latter meaning they share the same explanation; a group header does not count as an explanation, so the first key of every group must have its own explanation, stating its purpose, whether it is required, and how to obtain or generate it. Plaintext and `.sops` files may keep only the group headers; `.env.example` is authoritative for the per-key explanations.
5. **Optional keys**: an optional key that is unset by default is written as `# KEY=value` (at most one space after `#`); it also counts as a key, and it is not written as an empty value, so that runtime behaviour does not change.
6. **Order**: a directory has only one `.env.example`; each environment's files in that directory (such as `.env` and `*.sops`) use only the keys recorded in it and keep their relative order, and may use just a subset.

Example:

```dotenv
# Documentation only: placeholders, never a deployable input.
# --- Common ---
# Public domain of this host. Required; a DNS domain you control.
DOMAINNAME=hub.example.test
# Container timezone. Required; an IANA name (`timedatectl list-timezones`).
TZ=Asia/Singapore
# --- Dagu ---
# Host name for the proxy router. Required, e.g. dagu.<domain>.
DAGU_HOST_NAME=dagu.hub.example.test
# SMTP relay for Dagu notifications. Required; copy from your mail provider's settings.
DAGU_SMTP_HOST=smtp.example.test
DAGU_SMTP_PORT=587
# Debug logging. Optional; leave commented out to keep it off.
# DAGU_DEBUG=1
```

Remediation adjusts only layout and comments; it does not rename, add or remove keys. Under rule 3, "which keys go into `Common` and whether the grouping is sensible" is judged at review; checks do not judge it.

### mise tasks（mise 任务）

- `[判断]` Wrap installation, build, verification and common operations in mise tasks, reusing native CLIs and package managers.
- `[硬]` One task root per repository: the root mise configuration and its includes. Define every task there; tasks run from the repository root. A mise configuration in a subdirectory holds only `[env]` and `[tools]`, exists only to run native tools directly in that directory, and does not redefine a variable the root defines. A monorepo defines package tasks at the root as `<package>:<standard name>`, and the root `check` and `test` cover every package. This applies to tracked configuration only, not to third-party or submodule content.
- `[硬]` Standard names and their meaning. `check` and `setup` exist in every repository; `deps`, `test` and `fmt` exist when the repository has dependencies, tests or a formatter; `dev` and `clean` are optional.
  - `deps`: install locked dependencies non-interactively and idempotently, writing only ignored files in this checkout; CI and new worktrees call it unattended.
  - `setup`: initialize a new clone, run by a person in a terminal; running it again is cheap. Each step first runs a read-only check, which writes no files and installs no tools; when it passes, the step is reported present and skipped without asking. Low-risk steps run without asking: they are idempotent, write only ignored local material inside the clone or the repository's own git config, read or write no secrets, need no network authentication, and overwrite or delete no existing file. They include the work of `deps` (run from the script, not through mise `depends`, which runs before the script can see the terminal; its check is a fast, offline test that dependencies are up to date, and when that cannot be judged reliably `setup` runs `deps`), enabling hooks, creating a missing non-secret local file from its template, and installing mise tools. Every other step, such as writing decrypted secrets, generating or importing keys, logins, host trust, user-level state outside the clone, or anything that overwrites or deletes, is shown first and applied only after confirmation; a step whose class is in doubt is confirmed. For every tracked sops ciphertext whose plaintext is read from disk by a repository task or tool and whose plaintext is missing, it asks for confirmation, per file or once for all of them (default yes; production ciphertext is not special) and uses `secrets:decrypt` to generate the plaintext in the ciphertext's directory. It never overwrites an existing plaintext: it reports present when it matches, and when it differs or cannot compare reports the mismatch and points to `secrets:decrypt`, which preserves a different old plaintext as `.bak`. Ciphertexts decrypted only in memory (for example Terragrunt `sops_decrypt_file`, Ansible sops lookup, or `sops exec-env` / `exec-file`) are never written to disk; repository Repo rules name which ciphertexts `setup` decrypts. The confirmation defaults to yes (`[Y/n]`, Enter accepts); only a step that can lose data, such as overwriting or deleting local files, keys or uncommitted work, defaults to no (`[y/N]`). Output names the repository and, per step, what it does in plain words and its result; a command's own output is shown only when it fails, and the task sets `quiet = true` so mise does not echo the command. A declined or failed step does not stop the others, and the end summarizes what is ready, done, skipped and missing. With `WS_SETUP_SUMMARY=1`, set by a caller that initializes several repositories, it prints no per-step progress: only the questions of confirmed steps, each naming the repository and the action, and one final line of counts followed by the missing names, such as `ready 3, done 1, missing: cloudflare login`; a failed step still shows at most the last 20 lines of its command output. Without a terminal on stdin it only reports, runs no step, low-risk ones included, writes nothing, and exits non-zero when anything is missing. It never prints secret values, may change user-level state, and leaves `mise trust` to its caller.
  - `check`: the fast core gate run by the commit hook, after each change and before every merge into the base branch: formatting, lint, working-tree secret scan, validation and the core offline tests, within one minute on a developer machine. It does not run `deps`; after `deps` it needs no network and no credentials and writes only ignored files.
  - `check:full`: the release gate for every pull request from the base branch to `main`: `check` plus every remaining automated check (the full `test`, history secret scans, builds, browser and integration tests). When the repository has CI, CI runs it on pull requests to `main` as a required status check; without such CI, the maintainer runs it locally before the release. It may use the network and the CI platform's services and secrets; run locally, it names a missing prerequisite instead of skipping it.
  - `test`: run the tests only; with path or pattern arguments it runs only those tests. `fmt`: rewrite files in place; format conformance is part of `check`. `dev`: run the local development environment in the foreground. `clean`: delete generated files and caches, never plaintext secrets.
  - Do not change the meaning of a standard name; extend it with sub-tasks. A deviation is a registered exception in the repository's Repo rules.
- `[硬]` Git hooks live in the tracked `.githooks/` directory and `setup` enables them with `git config core.hooksPath .githooks`; `.githooks/pre-commit` only runs `mise run check`. Do not use a hook framework that downloads hook code. A repository with CI calls only mise tasks from it and runs them at the times below. A repository may have no CI or only part of it; the missing part is skipped, with no exception recorded in the repository.

  | When | What runs |
  | --- | --- |
  | Commit | the local hook runs `check` |
  | Push to the base branch | no CI |
  | Pull request to the base branch | CI runs `check` (guards external pull requests) |
  | Pull request from the base branch to `main` | CI runs `check:full`, a required status check |
  | Release tag | the release workflow runs `check:full` before it publishes |

- `[硬]` Naming: group with colons; a hyphen appears only inside a single word. Use `<standard name>:<variant>` (`check:l2`) or `<domain>:<action>` (`d1:backup`). Automation calls only `check` and `check:full`; any other `check:` variant (network, credentials, deploy targets, `check:ci` for a local reproduction of CI) is for manual runs only; steps that only run in CI and depend on its context or credentials are `ci:<step>`. When an operation exists, name it `deploy`, `rollback`, `smoke`, `logs`, `plan`, `apply`, `drift`, `output`, `backup` or `restore`; prefix the object (`tofu:plan`) only when the repository has more than one kind of object for that verb. Renames keep no aliases and update CI, documents and callers in the same commit. The `ws:` prefix is reserved for workspace-level tooling.
- `[硬]` Arguments: resolve path arguments against the calling directory (`$MISE_ORIGINAL_CWD`) and use absolute paths as given. Tasks that touch remote resources take the target explicitly (environment, instance, unit) with no default; the current directory never stands in for a target, and `.` is an explicit target. Derive context such as realm or environment from the target only; values inherited from a subdirectory `[env]` are only cross-checked, and a mismatch is an error. Credentials that belong to a target — its runtime secrets, state passphrases, and automation tokens scoped to one account, tenant or realm — come only from the target's secret store. Credentials that identify who acts — forge and registry logins, SSH and age keys, cloud CLI sign-ins such as AWS SSO profiles — come from the caller's environment (the person's own login or the CI platform's secrets) and are never committed; tasks select them explicitly by host or named profile, never a default profile, and check the identity read-only before writing.
- `[硬]` Project secrets are tracked sops-encrypted files of any format; user-level material belongs to `setup`. `secrets:edit`, `secrets:decrypt` and `secrets:encrypt` take a file path as their only target and find recipients in the nearest `.sops.yaml` above that file; only dotenv files derive an environment suffix from the file name. The plaintext name is the ciphertext name without its `.sops` segment (`.env.prod.sops` → `.env.prod`, `secrets.sops.yaml` → `secrets.yaml`); that path must be ignored, or `secrets:decrypt` refuses to write. `secrets:clean` takes no argument and deletes every plaintext that has a ciphertext, with its `.bak` and `.hash`, keeping ciphertexts and `*.example`. Remote secret operations take the target explicitly.

### Infrastructure & IaC（基础设施与 IaC）

Applies to repositories that manage infrastructure or hosts as code.

#### General（通用）

- `[判断]` Declare persistent resources as infrastructure as code wherever possible; treat manual changes as drift and record how they are reconciled. One-off operations that cannot be brought under IaC must be explicitly recorded as controlled exceptions in the implementation or the documentation.
- `[判断]` Separate capability installation from instance data: reusable implementations provide installation, generic configuration, input contracts and validation; real accounts, shares and storage bindings are declared by the owning project and not written inside the implementation.
- `[硬]` Keep component installation separate from stateful operations (such as storage import, mounting and migration). Ceasing to manage a capability (such as removing it from a capability group) only means it is no longer maintained; it does not mean uninstalling or deleting is allowed.
- `[硬]` Credentials a target owns are kept in its secret manager, and plaintext configuration holds only references. Never print resolved secrets when verifying final variables.
- `[硬]` Prefer native ansible/tofu commands. `mise` tasks may be used to simplify workflows; do not write scripts that wrap ansible/tofu deployment workflows. Data-plane helper programs, if really necessary, must be explicitly registered as exceptions in the project rules.

#### Ansible（Ansible 规则）

Applies to repositories that contain Ansible inventories, playbooks or roles.

- `[硬]` The Ansible inventory `hosts.yaml` expresses hosts, group membership and connection parameters. Host configuration goes in `host_vars/<host>.yaml`; group configuration goes in `.yaml` files under `group_vars/<group>/`. Do not mix a variable file and a directory of the same name.
- `[硬]` The Ansible root directory keeps only two playbook entry points: `init.yaml` (first-time administrator initialization) and `site.yaml` (routine convergence). Other playbooks go under `playbooks/`. `ansible.cfg`, dependency manifests, inventories and role/task files are organized by their respective purposes and are not moved as playbooks.
- `[硬]` Generic role defaults are authoritative in `defaults/main.yaml`. An inventory declares only explicit policy, version pins and environment differences, and does not copy the whole set of defaults.
- `[判断]` Each environment uses its own inventory. `all` holds only facts and policy common to all targets; group configuration belongs to the actual scope of sharing; host configuration expresses only exceptions. Account and storage inputs follow the same rule.
- `[硬]` Each variable is defined only once in each scope. Overrides across levels must express an explicit difference; do not rely on sibling groups or file load order to resolve conflicts.
- `[硬]` Dictionaries and lists are replaced as a whole by default. Merge explicitly only when needed, set no global implicit merging, and do not rely on highest-priority extra vars for routine configuration.
- `[判断]` Prefer orthogonal groups for optional capabilities; hosts join multiple capability groups as needed. Group membership is the only maintenance entry point for enabling a capability; do not keep a separate switch as well.

### Documentation（文档）

- `[判断]` Documentation should be lean and accurate, and consistent with the current implementation and configuration. Code and configuration are the source of truth for behaviour: architecture documents describe the current implementation, DevOps documents describe operations that are still valid, plans record goals, pending work and current status, and manuals guide users. Link instead of copying implementation details; fix or delete outdated, duplicated or invalid content.
- `[硬]` Long-lived documentation does not include verification reports, logs, scraped content, screenshots or one-off observations. Plan/status tables may stay in documentation, but traceable execution results in them must point to an exact commit, CI run or release record; product evidence that must be retained goes into the corresponding product data and its maintenance process.
- `[判断]` Troubleshooting documentation keeps only reusable diagnostic methods, not environment-specific state, observed results or event timelines.
<!-- topmaker-rules:end -->

---

## Repo rules（本仓规则）

- No repository-specific standards.
