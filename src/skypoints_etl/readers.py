"""Source readers. Each reader turns one physical file into ``RawRecord`` objects.

Readers do not judge the data; they only map it onto canonical field names and
note structural problems (wrong field count, detail before header ...). All
business rules live in ``validation.py``.
"""

from __future__ import annotations

import csv
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import config
from .dates import DateParseError, parse_date
from .models import WARN, Issue, RawRecord, ReadResult

_FILE_DATE = re.compile(r"_([0-9]{8})(?:_[0-9]{6,8})?\.[A-Za-z0-9]+$")


class FileStructureError(Exception):
    """The file cannot be processed at all (e.g. a mandatory header column is missing)."""


def business_date_from_filename(name: str) -> date | None:
    """Extract the YYYYMMDD business date from names like ``SKYPOINTS_MEMBERS_20240115.txt``."""
    match = _FILE_DATE.search(name)
    if not match:
        return None
    try:
        return parse_date(match.group(1), "YYYYMMDD")
    except DateParseError:
        return None


# --------------------------------------------------------------------------
# Pipe-delimited profile feed (|H| header, |D| detail, optional |T| trailer)
# --------------------------------------------------------------------------
def read_pipe_file(path: Path, start_sequence: int = 0) -> ReadResult:
    result = ReadResult()
    file_name = path.name
    business_date = business_date_from_filename(file_name)
    header: list[str] | None = None
    detail_count = 0
    sequence = start_sequence

    with path.open(encoding="utf-8-sig", newline="") as handle:
        for line_no, line in enumerate(handle, start=1):
            line = line.rstrip("\r\n")
            if not line.strip():
                continue

            parts = line.split("|")
            if parts and parts[0] == "":  # every record starts with the delimiter
                parts = parts[1:]
            record_type = parts[0].strip().upper() if parts else ""
            fields = parts[1:]

            if record_type == "H":
                if header is not None:
                    raise FileStructureError(f"{file_name}: more than one header record (line {line_no})")
                header = _map_pipe_header(fields, file_name)
                continue

            if record_type == "T":
                _check_trailer(fields, detail_count, file_name, line_no)
                continue

            sequence += 1
            record = RawRecord(
                source_system=config.PROFILE_SOURCE_SYSTEM,
                source_file=file_name,
                row_number=line_no,
                values={},
                date_formats=dict(config.PIPE_DATE_FORMATS),
                file_business_date=business_date,
                raw_line=line,
                load_sequence=sequence,
            )

            if record_type != "D":
                record.structural_errors.append(f"Unknown record type '{record_type}'")
            elif header is None:
                record.structural_errors.append("Detail record found before the header record")
            else:
                detail_count += 1
                if len(fields) != len(header):
                    record.structural_errors.append(
                        f"Expected {len(header)} fields from header, found {len(fields)}"
                    )
                record.values = {name: value for name, value in zip(header, fields)}
            result.records.append(record)

    if header is None:
        raise FileStructureError(f"{file_name}: header record (|H|) not found")
    return result


def _map_pipe_header(columns: list[str], file_name: str) -> list[str]:
    mapped: list[str] = []
    for column in columns:
        key = column.strip().upper()
        if key not in config.PIPE_HEADER_TO_FIELD:
            raise FileStructureError(f"{file_name}: unknown header column '{column}'")
        mapped.append(config.PIPE_HEADER_TO_FIELD[key])
    if len(set(mapped)) != len(mapped):
        raise FileStructureError(f"{file_name}: duplicate header columns")
    missing = [f for f in config.MANDATORY_FIELDS if f not in mapped]
    if missing:
        raise FileStructureError(f"{file_name}: mandatory columns missing from header: {missing}")
    return mapped


def _check_trailer(fields: list[str], detail_count: int, file_name: str, line_no: int) -> None:
    """A trailer that disagrees with the number of detail records means the file
    is incomplete or corrupt, so the whole file is rejected (nothing partial is loaded)."""
    declared = fields[0].strip() if fields else ""
    if not declared.isdigit() or int(declared) != detail_count:
        raise FileStructureError(
            f"{file_name}: trailer (line {line_no}) declares {declared or 'nothing'}, "
            f"file contains {detail_count} detail records"
        )


# --------------------------------------------------------------------------
# Regional extracts (CSV / XLSX) with their own column names
# --------------------------------------------------------------------------
def read_country_extract(path: Path, spec: dict[str, Any], start_sequence: int = 0) -> ReadResult:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        header, rows = _read_csv(path)
    elif suffix in (".xlsx", ".xlsm"):
        header, rows = _read_xlsx(path)
    else:
        raise FileStructureError(f"{path.name}: unsupported extract type '{suffix}'")

    result = ReadResult()
    column_map: dict[str, str] = spec["columns"]
    header_clean = [h.strip() if h is not None else "" for h in header]

    missing = [col for col in column_map if col not in header_clean]
    if missing:
        raise FileStructureError(f"{path.name}: expected columns missing: {missing}")
    for extra in (h for h in header_clean if h and h not in column_map):
        result.issues.append(Issue(
            severity=WARN, rule="UNMAPPED_SOURCE_COLUMN", source_file=path.name, field=extra,
            message=f"Column '{extra}' is not part of the mapping and was ignored",
        ))

    index = {name: header_clean.index(name) for name in column_map}
    sequence = start_sequence
    for row_number, row in rows:
        if all(_is_blank(cell) for cell in row):
            continue
        sequence += 1
        values: dict[str, str | None] = {}
        for source_col, field_name in column_map.items():
            pos = index[source_col]
            values[field_name] = _cell_to_text(row[pos]) if pos < len(row) else None
        values["country"] = spec["country"]
        result.records.append(RawRecord(
            source_system=spec["source_system"],
            source_file=path.name,
            row_number=row_number,
            values=values,
            date_formats=dict(spec["date_formats"]),
            file_business_date=business_date_from_filename(path.name),
            raw_line=" | ".join("" if c is None else str(c) for c in row),
            load_sequence=sequence,
        ))
    return result


def _read_csv(path: Path) -> tuple[list[str], list[tuple[int, list[Any]]]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        try:
            header = next(reader)
        except StopIteration as exc:
            raise FileStructureError(f"{path.name}: file is empty") from exc
        rows = [(reader.line_num, row) for row in reader]
    return header, rows


def _read_xlsx(path: Path) -> tuple[list[str], list[tuple[int, list[Any]]]]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook.worksheets[0]
        iterator = sheet.iter_rows(values_only=True)
        try:
            header = [None if c is None else str(c) for c in next(iterator)]
        except StopIteration as exc:
            raise FileStructureError(f"{path.name}: sheet is empty") from exc
        rows = [(i, list(r)) for i, r in enumerate(iterator, start=2)]
    finally:
        workbook.close()
    return header, rows


def _cell_to_text(cell: Any) -> str | None:
    """Excel gives typed cells; turn them into the text form the validators expect."""
    if cell is None:
        return None
    if isinstance(cell, datetime):
        return cell.date().isoformat()
    if isinstance(cell, date):
        return cell.isoformat()
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell))
    return str(cell)


def _is_blank(cell: Any) -> bool:
    return cell is None or (isinstance(cell, str) and not cell.strip())
