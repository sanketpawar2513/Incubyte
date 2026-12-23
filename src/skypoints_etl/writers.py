"""CSV/JSON writers. Dates are ISO-8601, booleans Y/N, NULL is an empty cell."""

from __future__ import annotations

import csv
import json
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from .models import Issue, MemberRecord, RawRecord
from .redemptions import RedemptionRow

MEMBER_COLUMNS = [
    "member_name", "member_id", "enrollment_date", "last_flight_date", "tier_code", "agent_name",
    "state", "country_raw", "country_code", "post_code", "dob", "is_active", "member_type",
    "age", "days_since_last_flight", "stale_member", "source_system", "source_file", "row_number",
    "file_business_date",
]

ISSUE_COLUMNS = ["severity", "rule", "source_file", "row_number", "record_key", "field", "value", "message"]

REDEMPTION_COLUMNS = ["member_id", "feed_date", "txn_id", "txn_date", "partner", "miles_redeemed", "status",
                      "source_file"]

REJECT_COLUMNS = ["source_file", "row_number", "source_system", "raw_record", "error_rules", "error_messages"]


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Y" if value else "N"
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def write_csv(path: Path, columns: list[str], rows: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        for row in rows:
            writer.writerow([_fmt(row.get(c)) for c in columns])
            count += 1
    return count


def write_members(path: Path, records: Iterable[MemberRecord]) -> int:
    return write_csv(path, MEMBER_COLUMNS, (asdict(r) for r in records))


def write_issues(path: Path, issues: Iterable[Issue]) -> int:
    return write_csv(path, ISSUE_COLUMNS, (asdict(i) for i in issues))


def write_redemptions(path: Path, rows: Iterable[RedemptionRow]) -> int:
    return write_csv(path, REDEMPTION_COLUMNS, (asdict(r) for r in rows))


def write_rejects(path: Path, rejects: Iterable[tuple[RawRecord, list[Issue]]]) -> int:
    def to_row(item: tuple[RawRecord, list[Issue]]) -> dict[str, Any]:
        raw, issues = item
        errors = [i for i in issues if i.severity == "ERROR"]
        return {
            "source_file": raw.source_file,
            "row_number": raw.row_number,
            "source_system": raw.source_system,
            "raw_record": raw.raw_line,
            "error_rules": ";".join(dict.fromkeys(i.rule for i in errors)),
            "error_messages": " | ".join(i.message for i in errors),
        }

    return write_csv(path, REJECT_COLUMNS, (to_row(x) for x in rejects))


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=_fmt) + "\n", encoding="utf-8")
