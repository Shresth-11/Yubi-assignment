"""The term sheet of a fixed-rate (or zero-coupon) bond.

A ``Bond`` is immutable and hashable, so a schedule built for it can be cached
and shared between threads and repeated quotes without copying.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Any, Mapping

from .dates import BusinessDayConvention, Calendar, WEEKENDS_ONLY
from .daycount import DayCount, parse_day_count
from .errors import BondInputError

ALLOWED_FREQUENCIES = (1, 2, 4, 12)
MAX_TENOR_YEARS = 100


class CouponBasis(str, Enum):
    """How a coupon amount is sized.

    FIXED   every regular period pays rate/frequency; a stub pays its share.
            Accrued interest is that coupon pro rata, so it reaches exactly
            the coupon on the payment date. Street convention for most
            government and corporate bonds.
    ACCRUAL every period pays rate x day-count fraction, so coupons vary
            with period length (e.g. ACT/365F notes).
    """

    FIXED = "fixed"
    ACCRUAL = "accrual"


@dataclass(frozen=True)
class Bond:
    coupon_rate: float  # decimal, 0.0718 for 7.18 %
    issue_date: date
    maturity_date: date
    frequency: int = 2  # coupons per year; compounding frequency for zeros
    day_count: DayCount = DayCount.THIRTY_360_US
    business_day_convention: BusinessDayConvention = BusinessDayConvention.FOLLOWING
    calendar: Calendar = WEEKENDS_ONLY
    first_coupon_date: date | None = None
    end_of_month: bool = True
    redemption: float = 100.0  # per 100 face
    coupon_basis: CouponBasis = CouponBasis.FIXED
    ex_coupon_days: int = 0  # calendar days before a coupon date the bond trades ex
    face: float = 100.0  # notional held; only scales cash amounts
    identifier: str = field(default="", compare=False)

    def __post_init__(self) -> None:
        _validate(self)

    @property
    def months_per_period(self) -> int:
        return 12 // self.frequency

    @property
    def is_zero_coupon(self) -> bool:
        return self.coupon_rate == 0.0


def _validate(b: Bond) -> None:
    if not (0.0 <= b.coupon_rate <= 1.0):
        raise BondInputError("Coupon must be between 0% and 100%.", "coupon_pct")
    if b.frequency not in ALLOWED_FREQUENCIES:
        raise BondInputError(
            f"Frequency must be one of {ALLOWED_FREQUENCIES} payments a year.", "frequency"
        )
    if b.maturity_date <= b.issue_date:
        raise BondInputError("Maturity must be after the issue date.", "maturity_date")
    if (b.maturity_date - b.issue_date).days > MAX_TENOR_YEARS * 366:
        raise BondInputError(f"Tenor above {MAX_TENOR_YEARS} years is not supported.", "maturity_date")
    if b.first_coupon_date is not None and not (b.issue_date < b.first_coupon_date <= b.maturity_date):
        raise BondInputError("First coupon must fall after issue and on or before maturity.", "first_coupon_date")
    if not (b.redemption > 0.0):
        raise BondInputError("Redemption must be positive.", "redemption")
    if not (b.face > 0.0):
        raise BondInputError("Face value must be positive.", "face")
    if not (0 <= b.ex_coupon_days <= 31):
        raise BondInputError("Ex-coupon period must be 0 to 31 days.", "ex_coupon_days")


# --------------------------------------------------------------------------- parsing

def parse_date(value: Any, field_name: str) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise BondInputError(f"'{value}' is not a date in YYYY-MM-DD form.", field_name) from None


def parse_float(value: Any, field_name: str) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise BondInputError(f"'{value}' is not a number.", field_name) from None
    if out != out or out in (float("inf"), float("-inf")):
        raise BondInputError("Value must be a finite number.", field_name)
    return out


def parse_int(value: Any, field_name: str) -> int:
    out = parse_float(value, field_name)
    if out != int(out):
        raise BondInputError(f"'{value}' must be a whole number.", field_name)
    return int(out)


def _enum(enum_cls, value: Any, field_name: str):
    try:
        return enum_cls(str(value).strip().lower())
    except ValueError:
        allowed = ", ".join(e.value for e in enum_cls)
        raise BondInputError(f"'{value}' is not one of: {allowed}.", field_name) from None


def bond_from_dict(d: Mapping[str, Any]) -> Bond:
    """Build a Bond from JSON/CSV fields. Coupon is given in percent."""
    if "coupon_pct" not in d or d.get("coupon_pct") in ("", None):
        raise BondInputError("Coupon is required.", "coupon_pct")
    for required in ("issue_date", "maturity_date"):
        if not d.get(required):
            raise BondInputError(f"{required.replace('_', ' ').capitalize()} is required.", required)

    holidays = d.get("holidays") or []
    if isinstance(holidays, str):
        holidays = [h for h in holidays.replace(";", " ").split() if h]

    first = d.get("first_coupon_date")
    eom = d.get("end_of_month", True)
    if isinstance(eom, str):
        eom = eom.strip().lower() not in ("0", "false", "no", "")

    return Bond(
        coupon_rate=parse_float(d["coupon_pct"], "coupon_pct") / 100.0,
        issue_date=parse_date(d["issue_date"], "issue_date"),
        maturity_date=parse_date(d["maturity_date"], "maturity_date"),
        frequency=parse_int(d.get("frequency", 2), "frequency"),
        day_count=parse_day_count(d.get("day_count", DayCount.THIRTY_360_US)),
        business_day_convention=_enum(
            BusinessDayConvention, d.get("business_day_convention", "following"), "business_day_convention"
        ),
        calendar=Calendar(holidays=frozenset(parse_date(h, "holidays") for h in holidays)),
        first_coupon_date=parse_date(first, "first_coupon_date") if first else None,
        end_of_month=bool(eom),
        redemption=parse_float(d.get("redemption", 100.0), "redemption"),
        coupon_basis=_enum(CouponBasis, d.get("coupon_basis", "fixed"), "coupon_basis"),
        ex_coupon_days=parse_int(d.get("ex_coupon_days", 0), "ex_coupon_days"),
        face=parse_float(d.get("face", 100.0), "face"),
        identifier=str(d.get("id", "")),
    )
