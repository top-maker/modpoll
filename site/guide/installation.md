# Installation

:::{only} preview
This site describes the 2.x preview.
:::

The three tools need Python 3.10 or later and are installed with [uv](https://docs.astral.sh/uv/), which keeps each
tool in its own environment. The same commands work in Windows PowerShell.

::::{only} preview
```bash
uv tool install --prerelease allow "modpoll==@modpoll-version@"
uv tool install --prerelease allow "modsim==@modsim-version@"
uv tool install --prerelease allow "modpoll-wot==@modpoll-wot-version@"
```
::::

::::{only} stable
```bash
uv tool install modpoll
uv tool install modsim
uv tool install modpoll-wot
```
::::

Modbus RTU support (pyserial) is included in modpoll since 2.0.0a12. For existing CSV installations use
`uv tool install 'modpoll<2'` and the [1.x documentation](https://top-maker.github.io/modpoll/1.x/). See
[v1 compatibility](../reference/modpoll/v1-compatibility.md) for tested platforms and hardware limits.

To upgrade within the 2.x line, or to uninstall:

::::{only} preview
```bash
uv tool install --upgrade --prerelease allow "modpoll<3"
uv tool uninstall modpoll
```

To use modpoll-wot as a library, add it to your project with `uv add --prerelease allow modpoll-wot` (or
`pip install --pre modpoll-wot`).
::::

::::{only} stable
```bash
uv tool install --upgrade "modpoll<3"
uv tool uninstall modpoll
```

To use modpoll-wot as a library, add it to your project with `uv add modpoll-wot` (or `pip install modpoll-wot`).
::::

Import from `modpoll_wot` only; its submodules are not a public interface. The package ships `py.typed`.

## Run with Docker

The images run without a local installation and show the tool version by default:

```bash
docker run --rm topmaker/modpoll:@modpoll-version@
```

::::{only} preview
A preview image has only its exact version as a tag. The `latest` tag is the newest stable version.
::::

::::{only} stable
The tag `2` is the newest 2.x version, `latest` is the newest stable version, and `1` stays on 1.x.
::::

To read a local configuration file, mount its folder into the container. On Linux, host networking connects the
container to a simulator on the host; `-d` (daemon mode) suppresses the tables:

```bash
docker run --rm --network host -v "$(pwd)/examples:/app/examples:ro" topmaker/modpoll:@modpoll-version@ \
  modpoll -d --tcp 127.0.0.1 --tcp-port 5020 --config /app/examples/modsim.tm.json
```
