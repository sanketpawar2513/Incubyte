"""Record-level and dataset-level data-quality rules.

Severity model
--------------
* ERROR - the row cannot be trusted or routed; it goes to the reject output.
* WARN  - the row is loaded, the problem is reported (an invalid optional value
          is loaded as NULL, never guessed).
* INFO  - informational, e.g. a row superseded by a later record.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date

from . import config
from .dates import DateParseError, compute_age, days_since, is_stale, parse_date
from .models import ERROR, WARN, Issue, MemberRecord, RawRecord

_DIGITS = re.compile(r"^[0-9]+$")


def normalize_text(value: str | None) -> str | None:
    """Trim; empty strings and the literal 'NULL' become ``None``."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.upper() == "NULL":
        return None
    return text


def member_key(name: str) -> str:
    """Normalised key column: case-insensitive, internal whitespace collapsed."""
    return " ".join(name.split()).casefold()


def validate_record(raw: RawRecord, as_of: date) -> tuple[MemberRecord | None, list[Issue]]:
    issues: list[Issue] = []
    values = {f: normalize_text(raw.values.get(f)) for f in config.CANONICAL_FIELDS}
    key = member_key(values["member_name"]) if values["member_name"] else ""

    def add(severity: str, rule: str, message: str, field: str = "", value: str | None = "") -> None:
        issues.append(Issue(
            severity=severity, rule=rule, message=message, source_file=raw.source_file,
            row_number=raw.row_number, field=field, value="" if value is None else str(value),
            record_key=values["member_name"] or "",
        ))

    for problem in raw.structural_errors:
        add(ERROR, "STRUCTURE_INVALID", problem)

    # 1. Mandatory fields
    for name in config.MANDATORY_FIELDS:
        if values[name] is None:
            add(ERROR, "MANDATORY_FIELD_MISSING", f"{name} is mandatory", name)

    # 2. Field lengths
    for name, max_len in config.FIELD_LENGTHS.items():
        val = values[name]
        if val is not None and len(val) > max_len:
            add(ERROR, "FIELD_LENGTH_EXCEEDED", f"{name} longer than {max_len} characters", name, val)

    # 3. Dates (strict, per-source layout)
    parsed: dict[str, date | None] = {}
    for name in config.DATE_FIELDS:
        val = values[name]
        parsed[name] = None
        if val is None:
            continue
        layout = raw.date_formats.get(name)
        if layout is None:
            add(ERROR, "DATE_LAYOUT_UNKNOWN", f"No date layout configured for {name}", name, val)
            continue
        try:
            parsed[name] = parse_date(val, layout)
        except DateParseError as exc:
            severity = ERROR if name in config.MANDATORY_FIELDS else WARN
            suffix = "" if severity == ERROR else "; loaded as NULL"
            add(severity, "INVALID_DATE", f"{name}: {exc}{suffix}", name, val)

    # 4. Country routing
    country_code = None
    country_raw = values["country"]
    if country_raw is None:
        add(ERROR, "COUNTRY_MISSING", "Country is required to route the member to a country table", "country")
    else:
        country_code = config.COUNTRY_ALIASES.get(country_raw.upper())
        if country_code is None:
            add(ERROR, "COUNTRY_UNMAPPED", f"No country table for code '{country_raw}'", "country", country_raw)
        elif country_raw.upper() != country_code:
            add(WARN, "COUNTRY_CODE_NON_STANDARD",
                f"'{country_raw}' is not ISO 3166-1 alpha-3; normalised to '{country_code}'",
                "country", country_raw)

    # 5. Domain values
    tier = values["tier_code"].upper() if values["tier_code"] else None
    if tier is not None and tier not in config.VALID_TIER_CODES:
        add(WARN, "TIER_CODE_UNKNOWN", f"Tier code '{tier}' is not one of {sorted(config.VALID_TIER_CODES)}",
            "tier_code", tier)
    active = values["is_active"].upper() if values["is_active"] else None
    if active is not None and active not in config.VALID_ACTIVE_FLAGS:
        add(WARN, "ACTIVE_FLAG_UNKNOWN", f"Is_Active '{active}' is not one of A/I", "is_active", active)
    member_type = values["member_type"].upper() if values["member_type"] else None
    if member_type is not None and member_type not in config.VALID_MEMBER_TYPES:
        add(WARN, "MEMBER_TYPE_UNKNOWN", f"Member type '{member_type}' is not one of I/C",
            "member_type", member_type)

    post_code = values["post_code"]
    if post_code is not None and not _DIGITS.match(post_code):
        add(WARN, "POST_CODE_NOT_NUMERIC", "Post code must be numeric; loaded as NULL", "post_code", post_code)
        post_code = None

    # 6. Cross-field / logical checks
    enrolled, flown, dob = parsed["enrollment_date"], parsed["last_flight_date"], parsed["dob"]
    if enrolled and enrolled > as_of:
        add(WARN, "ENROLLMENT_IN_FUTURE", f"Enrollment date {enrolled} is after {as_of}", "enrollment_date",
            enrolled.isoformat())
    if flown and flown > as_of:
        add(WARN, "FLIGHT_IN_FUTURE", f"Last flight date {flown} is after {as_of}", "last_flight_date",
            flown.isoformat())
    if enrolled and flown and flown < enrolled:
        add(WARN, "FLIGHT_BEFORE_ENROLLMENT", f"Last flight {flown} is before enrollment {enrolled}",
            "last_flight_date", flown.isoformat())
    if dob and enrolled and dob > enrolled:
        add(WARN, "DOB_AFTER_ENROLLMENT", f"Date of birth {dob} is after enrollment {enrolled}", "dob",
            dob.isoformat())
    age = compute_age(dob, as_of)
    if age is not None and not 0 <= age <= config.MAX_REASONABLE_AGE:
        add(WARN, "AGE_OUT_OF_RANGE", f"Age {age} is outside 0-{config.MAX_REASONABLE_AGE}", "dob",
            dob.isoformat() if dob else "")

    if any(i.severity == ERROR for i in issues):
        return None, issues

    record = MemberRecord(
        member_key=key,
        member_name=values["member_name"],
        member_id=values["member_id"],
        enrollment_date=enrolled,
        last_flight_date=flown,
        tier_code=tier,
        agent_name=values["agent_name"],
        state=values["state"].upper() if values["state"] else None,
        country_raw=country_raw,
        country_code=country_code,
        post_code=post_code,
        dob=dob,
        is_active=active,
        member_type=member_type,
        age=age,
        days_since_last_flight=days_since(flown, as_of),
        stale_member=is_stale(flown, as_of),
        source_system=raw.source_system,
        source_file=raw.source_file,
        row_number=raw.row_number,
        file_business_date=raw.file_business_date,
        load_sequence=raw.load_sequence,
    )
    return record, issues


# --------------------------------------------------------------------------
# Dataset-level checks (need to see more than one row)
# --------------------------------------------------------------------------
def check_member_id_consistency(records: list[MemberRecord]) -> list[Issue]:
    """Within one source file, flag

    * Member IDs whose length differs from the file's usual length
      (223457 vs 22345 vs 2256 in the sample suggests truncation), and
    * the same Member ID used by two different members.
    """
    issues: list[Issue] = []
    by_file: dict[str, list[MemberRecord]] = defaultdict(list)
    for rec in records:
        by_file[rec.source_file].append(rec)

    for file_name, rows in by_file.items():
        lengths = Counter(len(r.member_id) for r in rows)
        if len(rows) >= 3 and len(lengths) > 1:
            (modal_len, modal_count), *rest = lengths.most_common()
            if not rest or modal_count > rest[0][1]:
                for r in rows:
                    if len(r.member_id) != modal_len:
                        issues.append(Issue(
                            severity=WARN, rule="MEMBER_ID_LENGTH_ANOMALY", source_file=file_name,
                            row_number=r.row_number, field="member_id", value=r.member_id,
                            record_key=r.member_name,
                            message=(f"Member ID has {len(r.member_id)} characters; most IDs in this "
                                     f"file have {modal_len} (possible truncation)"),
                        ))

        owners: dict[str, set[str]] = defaultdict(set)
        for r in rows:
            owners[r.member_id].add(r.member_key)
        for r in rows:
            if len(owners[r.member_id]) > 1:
                issues.append(Issue(
                    severity=WARN, rule="MEMBER_ID_SHARED", source_file=file_name, row_number=r.row_number,
                    field="member_id", value=r.member_id, record_key=r.member_name,
                    message="Same Member ID is used by more than one member name in this file",
                ))
    return issues


__all__ = [
    "normalize_text",
    "member_key",
    "validate_record",
    "check_member_id_consistency",
]
