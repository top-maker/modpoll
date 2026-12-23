# modpoll-wot repository conventions

- Review the working tree and current branch before editing. This package lives in the modpoll repository's uv workspace; integrate changes into `v2` through a pull request with passing CI.
- This package owns the shared TM/TD executable profile, its bundled schemas, and the offline CLI. Modpoll, Modsim, Open Modbus Catalog, and ModioHub consume published releases only.
- Run `mise run wot:check` (or `mise run check` for the full repository) from the repository root before opening a pull request.
- Released versions and tags are immutable. Release this package first, then update the pins of its consumers. See the [release process](../../docs/release-process.md).
- Keep the package free of Modbus execution, schedulers, network services, and product metadata records.
- Use English and lowercase kebab-case filenames except where an external tool requires a different name.
