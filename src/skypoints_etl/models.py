"""Plain data containers shared by the pipeline stages."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

ERROR = "ERROR"  # record cannot be loaded -> reject table
WARN = "WARN"    # record is loaded, issue is reported
INFO = "INFO"    # informational (e.g. record superseded by a later one)


@dataclass(frozen=True)
class Issue:
    severity: str
    rule: str
    message: str
    source_file: str = ""
    row_number: int | None = None
    field: str = ""
    value: str = ""
    record_key: str = ""


@dataclass
class RawRecord:
    """One source row, still as text, mapped onto canonical field names."""

    source_system: str
    source_file: str
    row_number: int
    values: dict[str, str | None]
    date_formats: dict[str, str]
    file_business_date: date | None = None
    raw_line: str = ""
    load_sequence: int = 0
    structural_errors: list[str] = field(default_factory=list)


@dataclass
class MemberRecord:
    """A validated, typed member row with derived columns (staging grain)."""

    member_key: str
    member_name: str
    member_id: str
    enrollment_date: date
    last_flight_date: date | None
    tier_code: str | None
    agent_name: str | None
    state: str | None
    country_raw: str
    country_code: str
    post_code: str | None
    dob: date | None
    is_active: str | None
    member_type: str | None
    age: int | None
    days_since_last_flight: int | None
    stale_member: bool
    source_system: str
    source_file: str
    row_number: int
    file_business_date: date | None
    load_sequence: int


@dataclass
class ReadResult:
    records: list[RawRecord] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
