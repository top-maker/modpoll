# Modpoll 2.0.0

The first stable version of modpoll 2.x. The changes below are those since modpoll 1.6.

**Commands that write through MQTT need changes.** Commands that only read and v1 CSV configurations keep working.
Read [Migrate from v1 CSV](https://top-maker.github.io/modpoll/v2/guide/migrate-from-v1-csv.html) before you upgrade.

## Incompatible changes

- modpoll no longer writes to a device unless you add `--allow-write`. It then performs only commands that stay inside
  points declared writable: change `r` to `rw` in a CSV configuration. See
  [Writing through MQTT](https://top-maker.github.io/modpoll/v2/guide/migrate-from-v1-csv.html#writing-through-mqtt).
- The table, MQTT and `--export` now show the same number for one reading. Values are no longer rounded to three
  decimals; `--precision 3` brings that back. A 16-bit or 32-bit floating-point register is shown as the shortest decimal
  that names the same register value.
- `--once` exits with an error code when a block could not be read or the export failed.

## New

- `--config` also reads a W3C WoT Thing Model, which can be checked without a device. The format is detected from the
  content.
- Points can have an offset as well as a multiplier, with `modpoll:valueOffset` in a Thing Model.
- modsim 2.x can serve a snapshot written by `--export` as a simulated device.
- `--report` writes a verification report of a device. It is experimental.
- Two points can read the same address; 1.x could leave one of them out.
- Modbus RTU works without the extra `modpoll[serial]`.

## Install

```bash
uv tool install modpoll
```

To stay on 1.x, use `uv tool install 'modpoll<2'` or the image `topmaker/modpoll:1`. The image tag `latest` is 2.x from
this version on. The documentation of 1.x is at <https://top-maker.github.io/modpoll/1.x/>. modpoll 1.x gets fixes for wrong
readings and security problems for 6 more months.
