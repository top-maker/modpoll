"""The rules that the values of tagged points follow, checked on what a client reads."""

import math

PREFIXES = {"m": 1e-3, "": 1.0, "k": 1e3, "M": 1e6, "G": 1e9}
SYMBOLS = ("varh", "var", "Wh", "VA", "W", "V", "Hz", "A")
FLOATS = {"xsd:float": 2**-21, "xsd:double": 2**-50, "modpoll:float16": 2**-10}


def factor(unit):
    """The factor to the base unit."""
    symbol = (unit or "").replace("VAR", "var")
    if not symbol or symbol == "%":
        return 0.01 if symbol else 1.0
    name = next(s for s in SYMBOLS if symbol.endswith(s))
    return PREFIXES[symbol.removesuffix(name)]


class Readings:
    """The values by reading, in base units, each with the step of its point."""

    def __init__(self, document, values):
        self.values, self.steps, self.points = {}, {}, {}
        for name, prop in document["properties"].items():
            tag = str(prop.get("@type", ""))
            if not tag.startswith("modpoll:reading/"):
                continue
            reading = tag.removeprefix("modpoll:reading/")
            self.points[reading] = name
            if not isinstance(values[name], (int, float)) or "channel" in reading:
                continue
            form, scale = prop["forms"][0], factor(prop.get("unit"))
            step = float(form.get("modpoll:multiplier", 1))
            if form["modv:type"] in FLOATS:
                step = abs(values[name]) * FLOATS[form["modv:type"]]
            self.values[reading] = values[name] * scale
            self.steps[reading] = abs(step) * scale

    def agree(self, reading, expected, slack=0.0):
        if reading in self.values:
            allowed = self.steps[reading] * 0.51 + abs(expected) * 1e-9 + slack
            assert abs(self.values[reading] - expected) <= allowed, (
                f"{reading}: {self.values[reading]} instead of {expected}"
            )

    def check(self):
        """The rules of a meter, within the resolution of each point."""
        get = self.values.get
        volts = {
            n: get(f"voltage/l{n}-n", get(f"voltage/l{n}-unstated")) for n in (1, 2, 3)
        }
        phases = [n for n in volts if volts[n] is not None and get(f"current/l{n}")]
        for a, b in ((1, 2), (2, 3), (3, 1)):
            if volts[a] and volts[b]:
                line = math.sqrt(volts[a] ** 2 + volts[b] ** 2 + volts[a] * volts[b])
                self.agree(f"voltage/l{a}-l{b}", line)
        sums, slacks = [0.0, 0.0, 0.0], 0.0
        for n in phases:
            pf = get(f"power-factor/l{n}", get("power-factor/total", 0.95))
            s = volts[n] * self.values[f"current/l{n}"]
            # modpoll shows a 32-bit float in its shortest form, and the reactive power
            # depends strongly on a power factor near 1.
            slack = s * 2**-20
            slacks += slack
            for i, part in enumerate((pf, math.sqrt(1 - pf**2), 1)):
                kind = ("active", "reactive", "apparent")[i]
                self.agree(f"{kind}-power/l{n}", s * part, slack if i == 1 else 0)
                sums[i] += s * part
        if phases:
            assert sums[0] > 0
            self.agree("active-power/total", sums[0])
            self.agree("reactive-power/total", sums[1], slacks)
            self.agree("apparent-power/total", sums[2])
            self.agree("power-factor/total", sums[0] / sums[2])
        for kind in ("active", "reactive"):
            both = []
            for direction in ("import", "export"):
                counter = f"{kind}-energy/{direction}"
                tariffs = [
                    v
                    for r, v in self.values.items()
                    if r.startswith(f"{counter}/tariff-")
                ]
                if tariffs:
                    self.agree(f"{counter}/total", sum(tariffs))
                both.append(get(f"{counter}/total", sum(tariffs) if tariffs else None))
            if None not in both:
                self.agree(f"{kind}-energy/sum/total", sum(both))
                self.agree(f"{kind}-energy/unstated/total", sum(both))
