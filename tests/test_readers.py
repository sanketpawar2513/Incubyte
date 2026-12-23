from datetime import date
from pathlib import Path

import pytest

from skypoints_etl import config
from skypoints_etl.readers import (
    FileStructureError,
    business_date_from_filename,
    read_country_extract,
    read_pipe_file,
)

INPUT = Path(__file__).resolve().parents[1] / "data" / "input"
HEADER = "|H|Member_Name|Member_Id|Enrollment_Date|Last_Flight_Date|Tier_Code|Agent_Name|State|Country|DOB|Is_Active\n"


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_business_date_from_filename():
    assert business_date_from_filename("SKYPOINTS_MEMBERS_20240115.txt") == date(2024, 1, 15)
    assert business_date_from_filename("SKYPOINTS_MEMBERS_20240115_235959.txt") == date(2024, 1, 15)
    assert business_date_from_filename("IND.csv") is None
    assert business_date_from_filename("X_20241399.txt") is None


def test_sample_pipe_file_is_read_by_header():
    result = read_pipe_file(INPUT / "SKYPOINTS_MEMBERS_20240115.txt")
    assert [r.values["member_name"] for r in result.records] == ["Elena", "Ravi", "Mateo", "Nora", "Jacob"]
    first = result.records[0]
    assert first.values["dob"] == "03051985"
    assert first.values["is_active"] == "A"
    assert "post_code" not in first.values          # header has no Post_Code column
    assert first.row_number == 2
    assert first.file_business_date == date(2024, 1, 15)
    assert all(not r.structural_errors for r in result.records)


def test_pipe_file_handles_crlf_and_post_code_column(tmp_path):
    text = ("|H|Member_Name|Member_Id|Enrollment_Date|Post_Code|Country\r\n"
            "|D|Ana|1|20200101|12345|USA\r\n")
    result = read_pipe_file(_write(tmp_path, "M_20240101.txt", text))
    assert result.records[0].values == {
        "member_name": "Ana", "member_id": "1", "enrollment_date": "20200101", "post_code": "12345",
        "country": "USA",
    }


def test_field_count_mismatch_is_structural_error(tmp_path):
    result = read_pipe_file(_write(tmp_path, "m.txt", HEADER + "|D|Elena|223457|20101012\n"))
    assert "Expected 10 fields" in result.records[0].structural_errors[0]


def test_detail_before_header_and_unknown_record_type(tmp_path):
    text = "|D|Elena|1|20101012|20121013|GLD|Sam|CA|USA|03051985|A\n" + HEADER + "|X|junk\n"
    result = read_pipe_file(_write(tmp_path, "m.txt", text))
    assert "before the header" in result.records[0].structural_errors[0]
    assert "Unknown record type" in result.records[1].structural_errors[0]


def test_trailer_count_is_checked(tmp_path):
    good = HEADER + "|D|Elena|1|20101012|20121013|GLD|Sam|CA|USA|03051985|A\n|T|1\n"
    bad = HEADER + "|D|Elena|1|20101012|20121013|GLD|Sam|CA|USA|03051985|A\n|T|5\n"
    assert len(read_pipe_file(_write(tmp_path, "good.txt", good)).records) == 1
    with pytest.raises(FileStructureError, match="trailer"):
        read_pipe_file(_write(tmp_path, "bad.txt", bad))


@pytest.mark.parametrize(
    "text",
    [
        "|D|Elena|1|20101012\n",                                      # no header at all
        "|H|Member_Name|Member_Id|Enrollment_Date|Shoe_Size\n",        # unknown column
        "|H|Member_Name|Enrollment_Date\n",                            # mandatory column missing
        HEADER + HEADER,                                               # two headers
    ],
)
def test_file_level_structure_errors(tmp_path, text):
    with pytest.raises(FileStructureError):
        read_pipe_file(_write(tmp_path, "m.txt", text))


def test_india_extract_mapping():
    result = read_country_extract(INPUT / "IND.csv", config.COUNTRY_EXTRACTS["IND.csv"])
    vikas = result.records[0].values
    assert vikas["member_name"] == "Vikas"
    assert vikas["dob"] == "12/1/1998"
    assert vikas["member_type"] == "I"
    assert vikas["country"] == "IND"
    assert result.issues == []


def test_usa_extract_mapping():
    result = read_country_extract(INPUT / "USA.csv", config.COUNTRY_EXTRACTS["USA.csv"])
    assert [r.values["enrollment_date"] for r in result.records] == ["6152022", "1052022", "12282021"]
    assert all(r.values["country"] == "USA" for r in result.records)


def test_australia_extract_turns_excel_cells_into_text():
    result = read_country_extract(INPUT / "AUS.xlsx", config.COUNTRY_EXTRACTS["AUS.xlsx"])
    mike, jonnathan, cristina = (r.values for r in result.records)
    assert mike["member_id"] == "1"
    assert mike["dob"] == "NULL"
    assert mike["enrollment_date"] == "2022-05-11"
    assert jonnathan["enrollment_date"] == "2021-13-13"
    assert cristina["dob"] == "1998-03-12"
    assert [r.row_number for r in result.records] == [2, 3, 4]


def test_extract_missing_column_and_extra_column(tmp_path):
    spec = config.COUNTRY_EXTRACTS["USA.csv"]
    with pytest.raises(FileStructureError):
        read_country_extract(_write(tmp_path, "USA.csv", "ID,Name\n1,Sam\n"), spec)
    path = _write(tmp_path, "USA2.csv",
                  "ID,Name,TierCode,EnrollmentDate,FlightDate,Extra\n1,Sam,PLT,6152022,8202022,x\n")
    result = read_country_extract(path, spec)
    assert [i.rule for i in result.issues] == ["UNMAPPED_SOURCE_COLUMN"]
    assert len(result.records) == 1
