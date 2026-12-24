# Modsim 2.0.0

The first stable version of modsim 2.x. The changes below are those since modsim 1.0.

## Incompatible changes

- Without `--port`, modsim listens on port 5020, so it starts without special rights. `--port 502` selects the standard
  port.
- `--store`, `--slaves` and `--context` are removed. Only their default values were ever accepted; delete them from
  scripts.

## New

- `--config` simulates a device from a W3C WoT Thing Model, and `--data` sets its values. A snapshot that modpoll writes
  with `--export` can be used as it is.
- `modsim up` runs several devices on one listener from a deployment file.
- `--control` starts an HTTP interface that reads and sets points while modsim runs. It can also simulate faults: late
  answers, exception codes, missing answers and closed connections.

## Install

```bash
uv tool install modsim
```

To stay on 1.x, use `uv tool install 'modsim<2'` or the image `topmaker/modsim:1`. The image tag `latest` is 2.x from this
version on. The documentation is at <https://top-maker.github.io/modpoll/>.
