"""End-to-end run on the sample files shipped with the assessment."""

import csv
import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from skypoints_etl.pipeline import main, run

INPUT = Path(__file__).resolve().parents[1] / "data" / "input"
AS_OF = date(2026, 12, 21)


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


@pytest.fixture(scope="module")
def output(tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    summary = run(INPUT, out, AS_OF)
    return out, summary


def test_summary_counts(output):
    _, summary = output
    assert summary["member_records_read"] == 14
    assert summary["member_records_rejected"] == 1
    assert summary["member_records_staged"] == 13
    assert summary["member_records_superseded"] == 1
    assert summary["current_members"] == 12
    assert summary["country_tables"] == {
        "Table_USA": 3, "Table_India": 4, "Table_Philippines": 1, "Table_Canada": 1, "Table_Australia": 3,
    }
    assert summary["redemption_transactions"] == 2
    assert summary["files_rejected"] == []


def test_country_tables_content(output):
    out, _ = output
    names = {t: [r["member_name"] for r in read(out / f"{t}.csv")]
             for t in ("Table_USA", "Table_India", "Table_Philippines", "Table_Canada", "Table_Australia")}
    assert names == {
        "Table_USA": ["Elena", "John", "Sam"],
        "Table_India": ["Rahul", "Ravi", "Sameer", "Vikas"],
        "Table_Philippines": ["Mateo"],
        "Table_Canada": ["Nora"],
        "Table_Australia": ["Cristina", "Jacob", "Mike"],
    }


def test_no_member_in_two_country_tables(output):
    out, _ = output
    seen = []
    for path in out.glob("Table_*.csv"):
        seen += [r["member_name"].casefold() for r in read(path)]
    assert len(seen) == len(set(seen))


def test_derived_columns(output):
    out, _ = output
    elena = read(out / "Table_USA.csv")[0]
    assert elena["dob"] == "1985-03-05" and elena["age"] == "41"
    assert elena["days_since_last_flight"] == str((AS_OF - date(2012, 10, 13)).days)
    assert elena["stale_member"] == "Y"
    india = {r["member_name"]: r for r in read(out / "Table_India.csv")}
    assert (india["Vikas"]["age"], india["Rahul"]["age"], india["Sameer"]["age"]) == ("28", "44", "74")
    assert india["Rahul"]["member_type"] == "C"
    usa = {r["member_name"]: r for r in read(out / "Table_USA.csv")}
    assert usa["John"]["enrollment_date"] == "2022-01-05" and usa["John"]["age"] == ""
    aus = {r["member_name"]: r for r in read(out / "Table_Australia.csv")}
    assert aus["Mike"]["source_file"] == "AUS.xlsx" and aus["Mike"]["dob"] == ""
    assert aus["Jacob"]["country_raw"] == "AU" and aus["Jacob"]["country_code"] == "AUS"


def test_rejects_and_dq_report(output):
    out, _ = output
    rejects = read(out / "rejected_records.csv")
    assert [(r["source_file"], r["row_number"], r["error_rules"]) for r in rejects] == [
        ("AUS.xlsx", "3", "INVALID_DATE")]
    report = {(r["rule"], r["record_key"]) for r in read(out / "data_quality_report.csv")}
    assert report == {
        ("INVALID_DATE", "Jonnathan"),
        ("COUNTRY_CODE_NON_STANDARD", "Mateo"),
        ("COUNTRY_CODE_NON_STANDARD", "Jacob"),
        ("MEMBER_ID_LENGTH_ANOMALY", "Nora"),
        ("MEMBER_ID_LENGTH_ANOMALY", "Jacob"),
        ("MEMBER_MOVED_COUNTRY", "Mike"),
    }


def test_redemption_outputs(output):
    out, _ = output
    flat = read(out / "redemptions_flat.csv")
    assert [(r["txn_id"], r["miles_redeemed"], r["status"]) for r in flat] == [
        ("RX10091", "12000", "COMPLETED"), ("RX10092", "5000", "PENDING")]
    summary = {r["member_name"]: r for r in read(out / "member_redemption_summary.csv")}
    assert summary["Elena"]["completed_miles"] == "12000"
    assert summary["Elena"]["pending_miles"] == "5000"
    assert summary["Elena"]["target_table"] == "Table_USA"
    assert len(summary) == 12


def test_run_is_deterministic(output, tmp_path):
    out, _ = output
    run(INPUT, tmp_path, AS_OF)
    for path in out.iterdir():
        assert (tmp_path / path.name).read_bytes() == path.read_bytes(), path.name


def test_cli_and_bad_file(tmp_path):
    work = tmp_path / "in"
    shutil.copytree(INPUT, work)
    (work / "SKYPOINTS_MEMBERS_20240116.txt").write_text("no header here\n", encoding="utf-8")
    code = main(["--input", str(work), "--output", str(tmp_path / "out"), "--as-of", "2026-12-21"])
    assert code == 1                                            # good files still processed, bad one reported
    summary = json.loads((tmp_path / "out" / "run_summary.json").read_text())
    assert summary["files_rejected"][0]["file"] == "SKYPOINTS_MEMBERS_20240116.txt"
    assert summary["current_members"] == 12
    assert main(["--input", str(tmp_path / "missing")]) == 2
