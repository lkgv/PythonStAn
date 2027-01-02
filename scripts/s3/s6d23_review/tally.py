"""Small deterministic formatting helpers for the S6D23 statistical appendix."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from scripts.s3.s6d23_review import aggregate as a, common as c

EMPTY = "—"


def number(n):
    return f"{n:,}"


def signed(n):
    return f"{n:+,}" if n else "0"


def fraction(x, y):
    return f"{number(x)} / {number(y)}"


def shift(x, places=2):
    if x in (None, ""):
        return EMPTY
    value = float(x)
    return f"{value:+.{places}f}" if value else f"{0:.{places}f}"


def rate(x):
    if x in (None, ""):
        return EMPTY
    return f"{float(x):.2f}%"


def percent(x, y):
    return rate(a.frequency(x, y))


def seconds(x):
    return f"{float(x):,.2f}"


def table(header, rows):
    cols = header.split("|")
    data = [cols, ["---", *(["---:"] * (len(cols) - 1))]]
    for vals in rows:
        assert len(vals) == len(cols), (len(vals), len(cols), cols)
        cells = [number(v) if type(v) is int else str(v) for v in vals]
        assert all(cell and "|" not in cell and "\n" not in cell for cell in cells)
        data.append(cells)
    assert len(data) > 2
    return "\n".join("| " + " | ".join(line) + " |" for line in data)


def paired(item, name):
    return fraction(item[name + "_gain"], item[name + "_loss"])


def win(row):
    return " / ".join(str(row[x]) for x in ("wins", "ties", "losses"))


def test(v):
    return {1: "Pass", 0: "Miss", "": "Unscored"}[v]


def tail(n, d):
    return EMPTY if n is None else f"{n}/{d} ({float(Fraction(n, d)):.4f})"


@dataclass
class Build:
    mode: str
    tables: dict
    derived: dict
    stats: list
    allocation: tuple

    @property
    def title(self):
        return self.mode.title()

    def rows(self, key, **criteria):
        return [
            r
            for r in self.derived[key]
            if r["mode"] == self.mode and all(r[col] == v for col, v in criteria.items())
        ]

    def row(self, key, **criteria):
        (out,) = self.rows(key, **criteria)
        return out

    def summary(self, arm="L", view="Production"):
        return self.row("summary", arm=arm, view=view)

    def contrasts(self, ref, uid="pooled", left="L"):
        return self.row("contrasts", uid=uid, arm=left, control=ref)

    def agg(self, key, arm="L", view=None):
        return a.total(self.tables, key, self.mode, arm, view)

    def project(self, key, uid, arm="L", view=None):
        parts = (view,) if view else ()
        return self.tables[key][self.mode, uid, arm, *parts]

    def mask(self, scenario, arm="L"):
        by, _ = self.allocation
        return a.pooling(by[self.mode, u, arm, scenario] for u in c.UIDS)
