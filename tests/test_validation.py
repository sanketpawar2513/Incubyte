from datetime import date

import pytest

from skypoints_etl.validation import check_member_id_consistency, member_key, normalize_text, validate_record


def rules(issues):
    return sorted(i.rule for i in issues)


def test_clean_sample_row_is_typed_and_derived(make_raw, as_of):
    record, issues = validate_record(make_raw(), as_of)
    assert issues == []
    assert record.enrollment_date == date(2010, 10, 12)
    assert record.last_flight_date == date(2012, 10, 13)
    assert record.dob == date(1985, 3, 5)
    assert record.age == 41
    assert record.days_since_last_flight == (as_of - date(2012, 10, 13)).days
    assert record.stale_member is True
    assert record.country_code == "USA"
    assert record.member_key == "elena"


def test_recent_flyer_is_not_stale(make_raw, as_of):
    record, _ = validate_record(make_raw(last_flight_date="20261201"), as_of)
    assert record.stale_member is False
    assert record.days_since_last_flight == 20


@pytest.mark.parametrize("field", ["member_name", "member_id", "enrollment_date"])
@pytest.mark.parametrize("blank", [None, "", "   ", "NULL"])
def test_mandatory_fields(make_raw, as_of, field, blank):
    record, issues = validate_record(make_raw(**{field: blank}), as_of)
    assert record is None
    assert "MANDATORY_FIELD_MISSING" in rules(issues)


def test_optional_fields_may_be_empty(make_raw, as_of):
    record, issues = validate_record(
        make_raw(last_flight_date="", tier_code="", agent_name="", state="", dob="", is_active=""), as_of)
    assert issues == []
    assert record.age is None
    assert record.stale_member is True


def test_invalid_mandatory_date_rejects_row(make_raw, as_of):
    record, issues = validate_record(make_raw(enrollment_date="20101312"), as_of)
    assert record is None
    assert rules(issues) == ["INVALID_DATE"]


def test_invalid_optional_date_is_loaded_as_null(make_raw, as_of):
    record, issues = validate_record(make_raw(dob="13401985"), as_of)
    assert record is not None and record.dob is None and record.age is None
    assert [(i.rule, i.severity) for i in issues] == [("INVALID_DATE", "WARN")]


def test_field_length(make_raw, as_of):
    record, issues = validate_record(make_raw(member_id="1" * 19), as_of)
    assert record is None and rules(issues) == ["FIELD_LENGTH_EXCEEDED"]
    record, _ = validate_record(make_raw(member_id="1" * 18), as_of)
    assert record is not None


@pytest.mark.parametrize(("raw", "code", "warn"), [
    ("USA", "USA", False), ("usa", "USA", False), ("IND", "IND", False), ("CAN", "CAN", False),
    ("PHIL", "PHL", True), ("AU", "AUS", True), ("IN", "IND", True),
])
def test_country_normalisation(make_raw, as_of, raw, code, warn):
    record, issues = validate_record(make_raw(country=raw), as_of)
    assert record.country_code == code
    assert ("COUNTRY_CODE_NON_STANDARD" in rules(issues)) is warn


@pytest.mark.parametrize(("raw", "rule"), [("", "COUNTRY_MISSING"), ("ZZ", "COUNTRY_UNMAPPED")])
def test_unroutable_country_is_rejected(make_raw, as_of, raw, rule):
    record, issues = validate_record(make_raw(country=raw), as_of)
    assert record is None and rule in rules(issues)


def test_domain_and_post_code_warnings(make_raw, as_of):
    record, issues = validate_record(
        make_raw(tier_code="DIA", is_active="X", post_code="AB12"), as_of)
    assert record is not None and record.post_code is None
    assert rules(issues) == ["ACTIVE_FLAG_UNKNOWN", "POST_CODE_NOT_NUMERIC", "TIER_CODE_UNKNOWN"]


def test_logical_date_checks(make_raw, as_of):
    _, issues = validate_record(make_raw(enrollment_date="20150101", last_flight_date="20140101",
                                         dob="01012016"), as_of)
    assert rules(issues) == ["DOB_AFTER_ENROLLMENT", "FLIGHT_BEFORE_ENROLLMENT"]
    _, issues = validate_record(make_raw(enrollment_date="20270101", last_flight_date="20270105"), as_of)
    assert rules(issues) == ["ENROLLMENT_IN_FUTURE", "FLIGHT_IN_FUTURE"]
    _, issues = validate_record(make_raw(dob="01011890"), as_of)
    assert rules(issues) == ["AGE_OUT_OF_RANGE"]


def test_structural_errors_reject(make_raw, as_of):
    record, issues = validate_record(make_raw(structural_errors=["Expected 10 fields"]), as_of)
    assert record is None and rules(issues) == ["STRUCTURE_INVALID"]


def test_normalisers():
    assert normalize_text("  x ") == "x"
    assert normalize_text("null") is None
    assert member_key("  Mary   Ann ") == member_key("mary ann")


def test_member_id_length_anomaly_and_shared_id(make_raw, as_of):
    rows = [validate_record(make_raw(row_number=n, member_name=name, member_id=mid), as_of)[0]
            for n, (name, mid) in enumerate([("A", "223457"), ("B", "223458"), ("C", "223459"),
                                             ("D", "22345"), ("E", "2256"), ("F", "223457")], start=2)]
    issues = check_member_id_consistency(rows)
    anomalies = sorted(i.record_key for i in issues if i.rule == "MEMBER_ID_LENGTH_ANOMALY")
    shared = sorted(i.record_key for i in issues if i.rule == "MEMBER_ID_SHARED")
    assert anomalies == ["D", "E"]
    assert shared == ["A", "F"]
