import json
from datetime import date
from pathlib import Path

from skypoints_etl.redemptions import (
    check_orphans,
    deduplicate_transactions,
    flatten_redemptions,
    load_feed_documents,
    summarise_by_member,
)
from skypoints_etl.validation import validate_record

INPUT = Path(__file__).resolve().parents[1] / "data" / "input"


def doc(member_id="223457", feed_date="20240115", redemptions=None):
    if redemptions is None:
        redemptions = [
            {"txn_id": "RX10091", "txn_date": "20240110", "partner": "AeroLink", "miles_redeemed": 12000,
             "status": "COMPLETED"},
            {"txn_id": "RX10092", "txn_date": "20240113", "partner": "SkyPoints", "miles_redeemed": 5000,
             "status": "PENDING"},
        ]
    return {"member_id": member_id, "feed_date": feed_date, "redemptions": redemptions}


def test_sample_feed_flattens_to_one_row_per_transaction():
    rows, issues = flatten_redemptions(load_feed_documents(INPUT / "SKYPOINTS_REDEMPTIONS_20240115.json"), "f.json")
    assert issues == []
    assert [(r.member_id, r.txn_id, r.txn_date, r.partner, r.miles_redeemed, r.status) for r in rows] == [
        ("223457", "RX10091", date(2024, 1, 10), "AeroLink", 12000, "COMPLETED"),
        ("223457", "RX10092", date(2024, 1, 13), "SkyPoints", 5000, "PENDING"),
    ]
    assert all(r.feed_date == date(2024, 1, 15) for r in rows)


def test_feed_formats(tmp_path):
    array = tmp_path / "a.json"
    array.write_text(json.dumps([doc(), doc("223458")]))
    ndjson = tmp_path / "b.json"
    ndjson.write_text(json.dumps(doc()) + "\n" + json.dumps(doc("223458")) + "\n")
    assert len(load_feed_documents(array)) == 2
    assert len(load_feed_documents(ndjson)) == 2


def test_document_level_errors():
    _, issues = flatten_redemptions([doc(member_id=None), doc(feed_date="2024-01-15"),
                                     {"member_id": "1", "feed_date": "20240115", "redemptions": "x"}, "junk"], "f")
    assert sorted(i.rule for i in issues) == ["INVALID_DATE", "MANDATORY_FIELD_MISSING", "REDEMPTION_DOC_INVALID",
                                              "REDEMPTION_DOC_INVALID"]


def test_transaction_level_rules():
    items = [
        {"txn_id": None, "txn_date": "20240110", "miles_redeemed": 1, "status": "COMPLETED", "partner": "A"},
        {"txn_id": "T2", "txn_date": "20241310", "miles_redeemed": 1, "status": "COMPLETED", "partner": "A"},
        {"txn_id": "T3", "txn_date": "20240110", "miles_redeemed": -5, "status": "COMPLETED", "partner": "A"},
        {"txn_id": "T4", "txn_date": "20240110", "miles_redeemed": "500", "status": "COMPLETED", "partner": "A"},
        {"txn_id": "T5", "txn_date": "20240110", "miles_redeemed": True, "status": "COMPLETED", "partner": "A"},
        {"txn_id": "T6", "txn_date": "20240120", "miles_redeemed": 10, "status": "weird", "partner": ""},
    ]
    rows, issues = flatten_redemptions([doc(redemptions=items)], "f")
    assert [r.txn_id for r in rows] == ["T6"]                 # warnings still load
    by_sev = sorted((i.severity, i.rule) for i in issues)
    assert by_sev == [
        ("ERROR", "INVALID_DATE"), ("ERROR", "MANDATORY_FIELD_MISSING"), ("ERROR", "MILES_INVALID"),
        ("ERROR", "MILES_INVALID"), ("ERROR", "MILES_INVALID"),
        ("WARN", "PARTNER_MISSING"), ("WARN", "STATUS_UNKNOWN"), ("WARN", "TXN_AFTER_FEED_DATE"),
    ]


def test_duplicate_transaction_keeps_latest_feed():
    old, _ = flatten_redemptions([doc(feed_date="20240115")], "a")
    new, _ = flatten_redemptions([doc(feed_date="20240116", redemptions=[
        {"txn_id": "RX10092", "txn_date": "20240113", "partner": "SkyPoints", "miles_redeemed": 5000,
         "status": "COMPLETED"}])], "b")
    kept, issues = deduplicate_transactions(old + new)
    assert {r.txn_id: r.status for r in kept} == {"RX10091": "COMPLETED", "RX10092": "COMPLETED"}
    assert [i.rule for i in issues] == ["DUPLICATE_TXN_SUPERSEDED"]


def test_join_back_to_members_and_orphans(make_raw, as_of):
    elena, _ = validate_record(make_raw(), as_of)
    ravi, _ = validate_record(make_raw(row_number=3, member_name="Ravi", member_id="223458", country="IND"), as_of)
    rows, _ = flatten_redemptions([doc(), doc(member_id="999999", redemptions=[
        {"txn_id": "RX1", "txn_date": "20240110", "partner": "A", "miles_redeemed": 1, "status": "COMPLETED"}])], "f")
    orphans = check_orphans(rows, [elena, ravi])
    assert [(i.rule, i.value) for i in orphans] == [("ORPHAN_REDEMPTION", "999999")]

    summary = {s["member_name"]: s for s in summarise_by_member(rows, [elena, ravi])}
    assert summary["Elena"]["completed_miles"] == 12000
    assert summary["Elena"]["pending_miles"] == 5000
    assert summary["Elena"]["txn_count"] == 2
    assert summary["Elena"]["last_redemption_date"] == date(2024, 1, 13)
    assert summary["Ravi"]["txn_count"] == 0                    # LEFT JOIN keeps members without redemptions
