from datetime import date

from skypoints_etl import config
from skypoints_etl.transform import resolve_latest, split_by_country
from skypoints_etl.validation import validate_record


def build(make_raw, as_of, **kwargs):
    record, issues = validate_record(make_raw(**kwargs), as_of)
    assert record is not None, issues
    return record


def test_member_who_moved_lands_only_in_new_country(make_raw, as_of):
    old = build(make_raw, as_of, row_number=2, member_name="Mike", country="USA", last_flight_date="20211230")
    new = build(make_raw, as_of, row_number=3, member_name="Mike", country="AUS", last_flight_date="20220801")
    winners, issues = resolve_latest([new, old])       # input order must not matter
    assert winners["mike"] is new
    assert [(i.rule, i.row_number) for i in issues] == [("MEMBER_MOVED_COUNTRY", 2)]
    tables = split_by_country(winners)
    assert [r.member_name for r in tables["Table_Australia"]] == ["Mike"]
    assert tables["Table_USA"] == []


def test_key_match_is_case_and_space_insensitive(make_raw, as_of):
    a = build(make_raw, as_of, row_number=2, member_name="Mike", last_flight_date="20200101")
    b = build(make_raw, as_of, row_number=3, member_name=" MIKE ", last_flight_date="20210101")
    winners, _ = resolve_latest([a, b])
    assert list(winners.values()) == [b]


def test_tie_breakers(make_raw, as_of):
    # same flight date -> newer file business date wins
    older_file = build(make_raw, as_of, row_number=2, file_business_date=date(2024, 1, 1), country="USA")
    newer_file = build(make_raw, as_of, row_number=3, file_business_date=date(2024, 1, 2), country="CAN")
    winners, issues = resolve_latest([newer_file, older_file])
    assert winners["elena"] is newer_file and issues[0].rule == "MEMBER_MOVED_COUNTRY"

    # full tie -> later row in the load wins; same country -> DUPLICATE_SUPERSEDED
    first = build(make_raw, as_of, row_number=2)
    second = build(make_raw, as_of, row_number=3)
    winners, issues = resolve_latest([second, first])
    assert winners["elena"] is second
    assert [i.rule for i in issues] == ["DUPLICATE_SUPERSEDED"]


def test_record_with_flight_beats_record_without(make_raw, as_of):
    flown = build(make_raw, as_of, row_number=2, country="USA", last_flight_date="20120101")
    never = build(make_raw, as_of, row_number=3, country="IND", last_flight_date="")
    winners, _ = resolve_latest([flown, never])
    assert winners["elena"] is flown


def test_split_returns_every_configured_table(make_raw, as_of):
    tables = split_by_country({})
    assert set(tables) == set(config.COUNTRY_TABLES.values())
    assert all(rows == [] for rows in tables.values())
