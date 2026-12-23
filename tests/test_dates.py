from datetime import date

import pytest

from skypoints_etl.dates import DateParseError, compute_age, days_since, is_stale, parse_date


@pytest.mark.parametrize(
    ("value", "layout", "expected"),
    [
        ("20101012", "YYYYMMDD", date(2010, 10, 12)),
        ("03051985", "MMDDYYYY", date(1985, 3, 5)),
        ("3051985", "MMDDYYYY", date(1985, 3, 5)),      # leading zero lost by numeric storage
        ("6152022", "MMDDYYYY", date(2022, 6, 15)),
        ("1052022", "MMDDYYYY", date(2022, 1, 5)),      # 7 digits can only be a month < 10
        ("12282021", "MMDDYYYY", date(2021, 12, 28)),
        ("12/1/1998", "M/D/YYYY", date(1998, 12, 1)),
        ("8/13/1982", "M/D/YYYY", date(1982, 8, 13)),
        ("2022-05-11", "YYYY-MM-DD", date(2022, 5, 11)),
        (" 20101012 ", "YYYYMMDD", date(2010, 10, 12)),
        ("20240229", "YYYYMMDD", date(2024, 2, 29)),
    ],
)
def test_parse_date_valid(value, layout, expected):
    assert parse_date(value, layout) == expected


@pytest.mark.parametrize(
    ("value", "layout"),
    [
        ("2021-13-13", "YYYY-MM-DD"),   # month 13 (AUS.xlsx)
        ("20210230", "YYYYMMDD"),       # 30 February
        ("20230229", "YYYYMMDD"),       # not a leap year
        ("2010112", "YYYYMMDD"),        # 7 digits is not YYYYMMDD
        ("201010120", "YYYYMMDD"),
        ("2010-10-12", "YYYYMMDD"),
        ("ABCDEFGH", "YYYYMMDD"),
        ("305198", "MMDDYYYY"),
        ("13/01/2020", "M/D/YYYY"),
        ("1998-12-01", "M/D/YYYY"),
    ],
)
def test_parse_date_invalid(value, layout):
    with pytest.raises(DateParseError):
        parse_date(value, layout)


def test_parse_date_none_and_unknown_layout():
    assert parse_date(None, "YYYYMMDD") is None
    with pytest.raises(ValueError):
        parse_date("20200101", "DD.MM.YYYY")


@pytest.mark.parametrize(
    ("dob", "as_of", "age"),
    [
        (date(1985, 3, 5), date(2026, 12, 21), 41),
        (date(1985, 12, 21), date(2026, 12, 21), 41),   # birthday today
        (date(1985, 12, 22), date(2026, 12, 21), 40),   # birthday tomorrow
        (date(2000, 2, 29), date(2023, 2, 28), 22),     # leap-day birthday not reached yet
        (date(2000, 2, 29), date(2023, 3, 1), 23),
        (date(2000, 2, 29), date(2024, 2, 29), 24),
    ],
)
def test_compute_age(dob, as_of, age):
    assert compute_age(dob, as_of) == age


def test_compute_age_missing_dob():
    assert compute_age(None, date(2026, 12, 21)) is None


def test_stale_boundary_is_strictly_more_than_90_days():
    as_of = date(2026, 12, 21)
    assert days_since(date(2026, 9, 22), as_of) == 90
    assert is_stale(date(2026, 9, 22), as_of) is False   # exactly 90 days -> not stale
    assert is_stale(date(2026, 9, 21), as_of) is True    # 91 days -> stale
    assert is_stale(as_of, as_of) is False
    assert is_stale(None, as_of) is True                 # never flown
