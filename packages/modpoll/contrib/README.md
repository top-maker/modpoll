# Contributed device references

This directory holds contributed device mappings.
CSV files are v1 migration sources; modpoll 2.x loads them again through the
same `--config` content detection, and new configurations should still be
written as profile 1.0 Thing Models. Use the
[migration guide and AI prompt](https://top-maker.github.io/modpoll/v2/guide/migrate-from-v1-csv.html), then validate the new
file with `modpoll-wot validate MODEL --profile` and compare known device
readings.

The maintainer confirmed successful polling of an Eastron meter over physical
RS485 on 2026-10-28. This is manual hardware evidence in addition to automated
simulator and virtual-serial tests. The Eastron directory contains the contributed
SDM72D-M TD; validate a mapping for your device model and selected Unit ID before
use.

## Manufacturer documents

The manufacturers' documents are not distributed here. The table identifies the
copies the mappings were kept with, and names an official source where one was
found. All checks were made on 2026-12-24.

| Removed file | Manufacturer and model | Title and edition | SHA-256 | Official source |
| --- | --- | --- | --- | --- |
| `eastron/Eastron SDM120 MODBUS Protocol v2.4.pdf` | Eastron, SDM120 | SDM120-Modbus RTU Protocol, Modbus protocol implementation V2.4 | `9353b6813b2de3bcc85414988c93dee3177d655168123ff5ee194908b30d3f0c` | Not found. Eastron's [SDM120-M(MB) user manual, 2026 V1.1](https://www.eastrongroup.com/eastrongroup/2026/07/23/EastronSDM120-MMBUsermanualV11.pdf) is a different document without the register table. Checked: download page and web search of Eastron's site; the linked manual was downloaded, its SHA-256 differs, cover model SDM120-M(MB). |
| `eastron/Eastron SDM72D-M multi-function version V1.1.pdf` | Eastron, SDM72D-M (multi-function version) | SDM72D-M User Manual V1.1, 2019 | `fdeb238c671cebab0b6315235714a80573838214ea497794d58fc1ebd22560ef` | Other edition: [SDM72D-M user manual, 2026 V1.1](https://www.eastrongroup.com/eastrongroup/2026/04/17/EastronSDM72D-MUsermanualV11.pdf). The version number is the same, but the document is newer and has no register table. Checked: downloaded, SHA-256 differs, cover model SDM72D-M, contents list compared. |
| `huawei/smartlogger/Huawei SmartLogger Modbus.pdf` | Huawei, SmartLogger | SmartLogger ModBus Interface Definitions, Issue 35, 2020-02-20 | `87a0b6d3b183df1d558659be610f865f0b0941387461d21e048e7212cc88dadb` | Not found. Checked: web search of `support.huawei.com` and `solar.huawei.com`. |
| `huawei/sun2000/HUAWEI_SUN2000_245KTL28KTL_MODBUS_Interface_Definitions_20150715_JP.pdf` | Huawei, SUN2000 8–28KTL (as on the cover; the file name says 245KTL28KTL) | SUN2000 8–28KTL MODBUS Interface Definitions, Issue 01, 2015-04-07 | `a96736b31e92484676b67ef3326f375e9607e8b966f6c9c929ca73ef3fec58ae` | Not found. Checked: web search of `support.huawei.com` and `solar.huawei.com`. |
| `xy/XY-MD02.pdf` | Manufacturer not identified, XY-MD02 temperature and humidity transmitter | Untitled product description and Modbus protocol, no edition | `17217018efc49b088dd760070db77c70fb94eb9bb53906f5037f12350f916ae1` | Not found. Checked: the document names no manufacturer, and a web search showed no manufacturer's site. |

The Eastron links come from [Eastron's download
page](https://www.eastrongroup.com/download/). Pages on `support.huawei.com` are
built by scripts, so an automated fetch does not show which documents they offer
or whether a login is needed; that was not verified.

Contributed configurations are examples, not a required configuration library or
release gate. See the [validation record](../docs/validation.rst) for scope.
