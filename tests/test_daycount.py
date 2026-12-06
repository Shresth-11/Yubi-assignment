"""Day-count conventions against hand-checkable and published values."""

from datetime import date

import pytest

from bondengine.daycount import DayCount, day_count_days, parse_day_count, year_fraction
from bondengine.errors import BondInputError

D = date


def test_act_act_isda_example_from_isda_memo():
    # ISDA "EMU and market conventions", regular semi-annual period:
    # 61/365 (2003) + 121/366 (2004) = 0.497724380567
    assert year_fraction(DayCount.ACT_ACT_ISDA, D(2003, 11, 1), D(2004, 5, 1)) == pytest.approx(
        0.497724380567, abs=1e-12
    )


def test_act_act_icma_regular_period_is_exactly_half_a_year():
    yf = year_fraction(
        DayCount.ACT_ACT_ICMA, D(2003, 11, 1), D(2004, 5, 1),
        ref_start=D(2003, 11, 1), ref_end=D(2004, 5, 1), frequency=2,
    )
    assert yf == 0.5


def test_short_first_period_isda_and_icma_agree():
    # 1 Feb 1999 -> 1 Jul 1999, annual, reference period 1 Jul 1998 -> 1 Jul 1999.
    isda = year_fraction(DayCount.ACT_ACT_ISDA, D(1999, 2, 1), D(1999, 7, 1))
    icma = year_fraction(
        DayCount.ACT_ACT_ICMA, D(1999, 2, 1), D(1999, 7, 1),
        ref_start=D(1998, 7, 1), ref_end=D(1999, 7, 1), frequency=1,
    )
    assert isda == pytest.approx(150 / 365, abs=1e-15)
    assert icma == pytest.approx(150 / 365, abs=1e-15)


def test_isda_spans_several_years_and_handles_reversal():
    yf = year_fraction(DayCount.ACT_ACT_ISDA, D(2023, 7, 1), D(2025, 3, 1))
    expected = 184 / 365 + 366 / 366 + 59 / 365
    assert yf == pytest.approx(expected, abs=1e-15)
    assert year_fraction(DayCount.ACT_ACT_ISDA, D(2025, 3, 1), D(2023, 7, 1)) == pytest.approx(-expected)


@pytest.mark.parametrize(
    "conv, d1, d2, days",
    [
        # 31st handling
        (DayCount.THIRTY_360_US, D(2007, 1, 31), D(2007, 3, 31), 60),
        (DayCount.THIRTY_360_BOND_BASIS, D(2007, 1, 31), D(2007, 3, 31), 60),
        (DayCount.THIRTY_E_360, D(2007, 1, 31), D(2007, 3, 31), 60),
        # D1 not a 30/31, D2 = 31: only 30E/360 trims D2
        (DayCount.THIRTY_360_US, D(2007, 1, 15), D(2007, 3, 31), 76),
        (DayCount.THIRTY_360_BOND_BASIS, D(2007, 1, 15), D(2007, 3, 31), 76),
        (DayCount.THIRTY_E_360, D(2007, 1, 15), D(2007, 3, 31), 75),
        # end of February: only the US convention treats it as day 30
        (DayCount.THIRTY_360_US, D(2007, 2, 28), D(2007, 8, 31), 180),
        (DayCount.THIRTY_360_BOND_BASIS, D(2007, 2, 28), D(2007, 8, 31), 183),
        (DayCount.THIRTY_E_360, D(2007, 2, 28), D(2007, 8, 31), 182),
        (DayCount.THIRTY_360_US, D(2008, 2, 29), D(2009, 2, 28), 360),
        (DayCount.THIRTY_E_360, D(2007, 8, 31), D(2008, 2, 29), 179),
        # actual conventions count calendar days, leap day included
        (DayCount.ACT_365F, D(2024, 2, 1), D(2024, 3, 1), 29),
    ],
)
def test_day_count_days(conv, d1, d2, days):
    assert day_count_days(conv, d1, d2) == days


def test_fixed_denominators():
    assert year_fraction(DayCount.ACT_365F, D(2024, 1, 1), D(2025, 1, 1)) == 366 / 365
    assert year_fraction(DayCount.ACT_360, D(2024, 1, 1), D(2024, 7, 1)) == 182 / 360


def test_icma_without_reference_period_is_rejected():
    with pytest.raises(BondInputError):
        year_fraction(DayCount.ACT_ACT_ICMA, D(2024, 1, 1), D(2024, 7, 1))


@pytest.mark.parametrize("text, conv", [
    ("ACT/365F", DayCount.ACT_365F),
    ("act/act", DayCount.ACT_ACT_ICMA),
    ("30/360", DayCount.THIRTY_360_US),
    ("30e_360", DayCount.THIRTY_E_360),
])
def test_parse_aliases(text, conv):
    assert parse_day_count(text) is conv


def test_unknown_day_count_names_the_field():
    with pytest.raises(BondInputError) as err:
        parse_day_count("ACT/366")
    assert err.value.field == "day_count"
