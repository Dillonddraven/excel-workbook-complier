"""Decimal financial formulas. Callers supply a trapping decimal context."""

from __future__ import annotations

from collections.abc import Callable
from decimal import MAX_EMAX, MIN_EMIN, Decimal, localcontext

ZERO, ONE = Decimal(0), Decimal(1)


class ExcelError(Exception):
    """An error value that Excel itself would return."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Unsupported(Exception):
    """Excel may produce a value, but this engine cannot claim to know it."""


def _growth(rate: Decimal, nper: Decimal) -> Decimal:
    if rate <= -1:
        raise Unsupported("rate_at_or_below_minus_one")
    return (1 + rate) ** nper


def _due(kind: Decimal) -> Decimal:
    if kind not in (0, 1):
        raise Unsupported("payment_type")
    return kind


def _annuity(rate: Decimal, nper: Decimal, kind: Decimal) -> Decimal:
    """Future value of one unit paid each period."""
    if abs(rate) < Decimal("1e-30"):
        return nper
    return (1 + rate * _due(kind)) * (_growth(rate, nper) - 1) / rate


def pmt(
    rate: Decimal,
    nper: Decimal,
    pv: Decimal,
    fv: Decimal = ZERO,
    kind: Decimal = ZERO,
) -> Decimal:
    _due(kind)
    if nper == 0:
        raise ExcelError("#NUM!")
    return -(pv * _growth(rate, nper) + fv) / _annuity(rate, nper, kind)


def fv(
    rate: Decimal,
    nper: Decimal,
    payment: Decimal,
    pv: Decimal = ZERO,
    kind: Decimal = ZERO,
) -> Decimal:
    _due(kind)
    return -(pv * _growth(rate, nper) + payment * _annuity(rate, nper, kind))


def pv(
    rate: Decimal,
    nper: Decimal,
    payment: Decimal,
    future: Decimal = ZERO,
    kind: Decimal = ZERO,
) -> Decimal:
    _due(kind)
    return -(future + payment * _annuity(rate, nper, kind)) / _growth(rate, nper)


def nper(
    rate: Decimal,
    payment: Decimal,
    pv: Decimal,
    fv: Decimal = ZERO,
    kind: Decimal = ZERO,
) -> Decimal:
    _due(kind)
    if rate == 0:
        if payment == 0:
            raise ExcelError("#NUM!")
        return -(pv + fv) / payment
    _growth(rate, ONE)
    level = payment * (1 + rate * kind) / rate
    if level + pv == 0 or (level - fv) / (level + pv) <= 0:
        raise ExcelError("#NUM!")
    return ((level - fv) / (level + pv)).ln() / (1 + rate).ln()


def ipmt(
    rate: Decimal,
    per: Decimal,
    nper: Decimal,
    pv: Decimal,
    future: Decimal = ZERO,
    kind: Decimal = ZERO,
) -> Decimal:
    if per < 1 or per > nper:
        raise ExcelError("#NUM!")
    if per != int(per):
        raise Unsupported("fractional_period")
    payment = pmt(rate, nper, pv, future, kind)
    if kind == 1 and per == 1:
        return ZERO
    interest = fv(rate, per - 1, payment, pv, kind) * rate
    return interest / (1 + rate) if kind == 1 else interest


def cumulative(
    principal: bool,
    rate: Decimal,
    nper: Decimal,
    pv: Decimal,
    first: Decimal,
    last: Decimal,
    kind: Decimal,
) -> Decimal:
    if (
        rate <= 0
        or nper <= 0
        or pv <= 0
        or first < 1
        or last < first
        or last > nper
        or kind not in (0, 1)
    ):
        raise ExcelError("#NUM!")
    if any(x != int(x) for x in (nper, first, last)):
        raise Unsupported("fractional_period")
    interest = sum(
        (
            ipmt(rate, Decimal(p), nper, pv, ZERO, kind)
            for p in range(int(first), int(last) + 1)
        ),
        ZERO,
    )
    if not principal:
        return interest
    return pmt(rate, nper, pv, ZERO, kind) * (last - first + 1) - interest


def npv(rate: Decimal, flows: list[Decimal]) -> Decimal:
    if rate == -1:
        raise ExcelError("#DIV/0!")
    total, factor = ZERO, ONE
    for flow in flows:
        factor /= 1 + rate
        total += flow * factor
    return total


def mirr(flows: list[Decimal], finance: Decimal, reinvest: Decimal) -> Decimal:
    gains = [max(f, ZERO) for f in flows]
    costs = [min(f, ZERO) for f in flows]
    if not any(gains) or not any(costs):
        raise ExcelError("#DIV/0!")
    if finance <= -1 or reinvest <= -1:
        raise Unsupported("rate_at_or_below_minus_one")
    n = len(flows)
    top = -npv(reinvest, gains) * (1 + reinvest) ** n
    ratio = top / (npv(finance, costs) * (1 + finance))
    return ratio ** (ONE / (n - 1)) - 1


def _only_root(value: Callable[[Decimal], Decimal], flows: list[Decimal]) -> Decimal:
    """Find the one positive discount factor guaranteed by a single sign change.

    With several sign changes Excel's answer depends on its guess and undocumented
    search path, so no root is preferred here.
    """
    signs = [f > 0 for f in flows if f]
    changes = sum(a != b for a, b in zip(signs, signs[1:], strict=False))
    if changes == 0:
        raise ExcelError("#NUM!")
    if changes > 1:
        raise Unsupported("ambiguous_root")
    at_one = value(ONE)
    if at_one == 0:
        return ONE
    grow = (at_one > 0) == signs[0]
    near = far = ONE
    for _ in range(64):
        far = near * 2 if grow else near / 2
        if (value(far) > 0) != (at_one > 0):
            break
        near = far
    else:
        raise ExcelError("#NUM!")
    for _ in range(90):
        middle = (near + far) / 2
        if (value(middle) > 0) == (at_one > 0):
            near = middle
        else:
            far = middle
    return (near + far) / 2


# Upper bound on polynomial evaluations in _only_root, for the caller's work budget.
ROOT_PASSES = 155


def irr(flows: list[Decimal]) -> Decimal:
    def value(factor: Decimal) -> Decimal:
        total = ZERO
        for flow in reversed(flows):
            total = total * factor + flow
        return total

    with localcontext() as wide:
        wide.Emax, wide.Emin = MAX_EMAX, MIN_EMIN
        return 1 / _only_root(value, flows) - 1


def xirr(flows: list[Decimal], days: list[int]) -> Decimal:
    if min(days) < days[0] or not any(f > 0 for f in flows) or min(flows) >= 0:
        raise ExcelError("#NUM!")
    # Sum flows on the same date so ordering within a day cannot affect the count.
    totals: dict[int, Decimal] = {}
    for day, flow in zip(days, flows, strict=True):
        totals[day - days[0]] = totals.get(day - days[0], ZERO) + flow
    timeline = sorted(totals.items())

    def value(factor: Decimal) -> Decimal:
        return sum((flow * factor**day for day, flow in timeline), ZERO)

    with localcontext() as wide:
        wide.Emax, wide.Emin = MAX_EMAX, MIN_EMIN
        return 1 / _only_root(value, [f for _, f in timeline]) ** 365 - 1


def xnpv(rate: Decimal, flows: list[Decimal], days: list[int]) -> Decimal:
    if rate <= -1 or min(days) < days[0]:
        raise ExcelError("#NUM!")
    if rate < 0:
        raise Unsupported("negative_rate")
    base = (1 + rate) ** (ONE / 365)
    return sum(
        (f / base ** (d - days[0]) for f, d in zip(flows, days, strict=True)), ZERO
    )


def rate(
    nper: Decimal,
    payment: Decimal,
    pv: Decimal,
    future: Decimal = ZERO,
    kind: Decimal = ZERO,
) -> Decimal:
    if nper <= 0:
        raise ExcelError("#NUM!")
    if nper != int(nper):
        raise Unsupported("fractional_period")
    flows = [pv] + [payment] * int(nper)
    if _due(kind) == 1:
        flows = [pv + payment] + [payment] * (int(nper) - 1) + [ZERO]
    flows[-1] += future
    return irr(flows)


def effect(nominal: Decimal, periods: Decimal) -> Decimal:
    periods = Decimal(int(periods))
    if nominal <= 0 or periods < 1:
        raise ExcelError("#NUM!")
    return (1 + nominal / periods) ** periods - 1


def nominal(effective: Decimal, periods: Decimal) -> Decimal:
    periods = Decimal(int(periods))
    if effective <= 0 or periods < 1:
        raise ExcelError("#NUM!")
    return periods * ((1 + effective) ** (1 / periods) - 1)


def syd(cost: Decimal, salvage: Decimal, life: Decimal, per: Decimal) -> Decimal:
    if life <= 0 or per < 1 or per > life:
        raise ExcelError("#NUM!")
    return (cost - salvage) * (life - per + 1) * 2 / (life * (life + 1))
