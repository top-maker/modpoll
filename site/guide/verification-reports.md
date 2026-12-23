# Verification reports

Verification reports are experimental: the report, its schema and the choice of points may change in a minor version.

Adding `--report` to a normal read checks on real hardware that Modbus communication with a Thing Model works. It
does not test the functions of the device. modpoll reads a small set of points once, read-only, without retries and
with a timeout of at most 10 seconds, so a lost request is a result and not something to repeat. `--report FILE`
writes the verification report (`-` prints it); a bare `--report` asks where to save. The report stays on your
computer: `--report` does not send it anywhere.

```sh
modpoll --config examples/modsim.tm.json --tcp 192.168.1.20 --unit-id 3 --points input_reg01,holding_reg01 --report report.json
```

## Two levels

- **Communication verified:** every point in the report has the result `ok`, and every identity point has `match`.
  The addresses answer and can be decoded; the values may still be wrong.
- **Value confirmed:** you compared a named point with the device's display, a meter or a known signal, and it
  agreed. It holds for that point only.

Neither level verifies the whole Thing Model.

## Which points are read

| Thing Model | `modpoll --report` reads |
| --- | --- |
| A readable point has a [reading tag](../reference/modpoll-wot/profile.md#reading-tags) | The tagged readable points and the identity points, whatever the size of the model. Of a group of numbered readings, only the lowest number |
| No tag, at most 32 readable points | All of them |
| No tag, more than 32 readable points | Nothing. modpoll shows how to name points and stops |

`--points NAME,...` names the points of any model instead: property names of the Thing Model, separated by commas.
A point whose name contains a comma cannot be chosen
there. Identity points are always added. A report holds at most 32 points; a larger choice, an unknown name or a point that
cannot be read stops modpoll before anything is read. This choice is the behaviour of the tool, not part of the
Thing Model format, and may change in a minor version.

modpoll reads each block of `modpoll:acquisition` that holds a chosen point, once and as a whole, and no other. The
table shows the chosen points. A point that was not chosen affects neither the report nor the exit code. `--export`
still writes the snapshot of the same read; modpoll refuses it together with `--report` when a block is left out,
so export in a run without `--report` then.

For each group of numbered readings, modpoll prints what was read and what was not:

```text
pv-voltage/mppt: 1 read; 2-10 not verified.
```

## What a report does not prove

A report says nothing about points it does not list, including the second and every later channel of a group. A
wrong address there goes unnoticed. A wrong address that answers also passes, unless you compare the value with the
device's display, a meter or a known signal. A report cannot prove that a device was read at all. It never verifies
the whole Thing Model.

## The report

A report has schema 6 and records, for each point, whether the read worked (`ok`, a Modbus `exception` with its code,
`no-response`, or `not-tested` when the answer could not be decoded) and your judgment of the value: `confirmed`,
`rejected` or `unchecked`. The report holds no address, Unit ID, serial number or value read; review it before
sharing. Check it with `modpoll-wot validate-report report.json --model model.tm.json` (see the
[report schema](../reference/modpoll-wot/profile.md#verification-reports)).

A point whose DataSchema declares `const` (an identity point, such as a meter code) is compared with the value
read, and the report records `match` or `mismatch` and the constant of the Thing Model, never the value read.

## Confirm values

On a terminal, modpoll lists the values it read and asks which points agreed and which were wrong. Answer with
property names from the list, separated by commas, so a point whose name contains a comma cannot be chosen at
these questions. An empty answer changes nothing:

```text
Values read:
  input_reg01: 1
  holding_reg01: 1
Compare them with the device's display, a meter or a known signal.
Points that agreed (names, Enter for none): input_reg01
Points that were wrong (names, Enter for none):
```

The same is possible with options, which also work without a terminal:

```sh
modpoll --config meter.tm.json --tcp 192.168.1.20 --report report.json --confirm voltage_l1 --reject current_l1
```

A point cannot be named with both options. When the read of a named point fails, the report is still written
with that point `unchecked`, modpoll says that it was not judged, and the exit code is 1. The
former `--confirm all` is removed: name each point you compared.

When a read fails, modpoll lists each failed block as the device answered it, without guessing why:

```text
Group 3 of 8 (holding registers 40-59): exception code 02 (illegal data address).
Group 5 of 8 (input registers 0-59): no response.
21 of 32 points in the report were read.
```

When a block gets no response before the device has answered anything, the remaining blocks are not tried:

```text
Group 1 of 8 (holding registers 0-19): no response.
Groups 2-8 of 8: not tried.
0 of 32 points in the report were read.
```

## Exit code

The exit code is 1 when a point of the report was not read or an identity point does not match. The report is still
written.
