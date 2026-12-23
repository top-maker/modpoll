# modpoll-wot (experimental)

The executable W3C WoT Thing Model profile that [modpoll](https://pypi.org/project/modpoll/) and
[modsim](https://pypi.org/project/modsim/) share: offline TM/TD validation, TD export, point and model
fingerprints, and the schemas of simulation data and verification reports. It executes no Modbus requests.

```bash
uv add --prerelease allow modpoll-wot      # or: pip install --pre modpoll-wot
uvx --prerelease allow modpoll-wot validate device.tm.json --profile
```

Import from `modpoll_wot` only; its submodules are not a public interface.

From version 1.0.0, modpoll-wot promises the Thing Model format and the fingerprints for the long term. Everything
else is experimental, and until 1.0.0 every part can still change. The [contract](CONTRACT.md) lists both, and what
an upgrade requires.

**Documentation:** <https://top-maker.github.io/modpoll/v2/> ([profile](profile.md),
[contract](CONTRACT.md)). For development, see [CONTRIBUTING.md](CONTRIBUTING.md).

[Trial Thing Models](https://github.com/top-maker/modpoll/tree/v2/packages/modpoll-wot/tests/fixtures/trial) of a solar
inverter, a frequency converter and a temperature controller test the format outside electricity meters and I/O
modules. They are test data, not catalog products; `left-out.json` next to them lists what the format cannot express yet.
