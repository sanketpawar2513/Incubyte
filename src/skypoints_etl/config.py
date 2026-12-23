"""Central configuration: record layout, data-quality rules and country routing.

Everything that a business user might reasonably change (a new country, a new
tier code, the stale threshold) lives here so the pipeline code does not change.
"""

from __future__ import annotations

# --------------------------------------------------------------------------
# Canonical member record (order follows the Detail Record Layout in the spec)
# --------------------------------------------------------------------------
CANONICAL_FIELDS: tuple[str, ...] = (
    "member_name",
    "member_id",
    "enrollment_date",
    "last_flight_date",
    "tier_code",
    "agent_name",
    "state",
    "country",
    "post_code",
    "dob",
    "is_active",
    "member_type",  # extra attribute delivered by the India extract (I/C)
)

# Header names used in the pipe-delimited feed -> canonical field name.
# Matching is case-insensitive. Post_Code is in the spec but missing from the
# sample header, which is why parsing is header-driven and not positional.
PIPE_HEADER_TO_FIELD: dict[str, str] = {
    "MEMBER_NAME": "member_name",
    "MEMBER_ID": "member_id",
    "ENROLLMENT_DATE": "enrollment_date",
    "LAST_FLIGHT_DATE": "last_flight_date",
    "TIER_CODE": "tier_code",
    "AGENT_NAME": "agent_name",
    "STATE": "state",
    "COUNTRY": "country",
    "POST_CODE": "post_code",
    "DOB": "dob",
    "IS_ACTIVE": "is_active",
}

# Date formats of the pipe-delimited profile feed.
PIPE_DATE_FORMATS: dict[str, str] = {
    "enrollment_date": "YYYYMMDD",
    "last_flight_date": "YYYYMMDD",
    "dob": "MMDDYYYY",
}

# Spec: Mandatory = Y
MANDATORY_FIELDS: tuple[str, ...] = ("member_name", "member_id", "enrollment_date")

# Spec: Key Column = Y
KEY_FIELD = "member_name"

DATE_FIELDS: tuple[str, ...] = ("enrollment_date", "last_flight_date", "dob")

# Spec: Field Length (dates are checked by parsing, not by length, because the
# country extracts deliver them in other layouts such as 12/1/1998).
FIELD_LENGTHS: dict[str, int] = {
    "member_name": 255,
    "member_id": 18,
    "tier_code": 5,
    "agent_name": 255,
    "state": 5,
    "country": 5,
    "post_code": 5,
    "is_active": 1,
    "member_type": 1,
}

VALID_TIER_CODES: frozenset[str] = frozenset({"SLV", "GLD", "PLT"})
VALID_ACTIVE_FLAGS: frozenset[str] = frozenset({"A", "I"})
VALID_MEMBER_TYPES: frozenset[str] = frozenset({"I", "C"})

STALE_AFTER_DAYS = 90
MAX_REASONABLE_AGE = 120

# --------------------------------------------------------------------------
# Country routing. Source systems send a mix of ISO-3, ISO-2 and home-grown
# codes (USA, AU, PHIL ...). Everything is normalised to ISO 3166-1 alpha-3.
# --------------------------------------------------------------------------
COUNTRY_ALIASES: dict[str, str] = {
    "USA": "USA", "US": "USA",
    "IND": "IND", "IN": "IND", "INDIA": "IND",
    "PHL": "PHL", "PH": "PHL", "PHIL": "PHL",
    "CAN": "CAN", "CA": "CAN",
    "AUS": "AUS", "AU": "AUS",
}

COUNTRY_TABLES: dict[str, str] = {
    "USA": "Table_USA",
    "IND": "Table_India",
    "PHL": "Table_Philippines",
    "CAN": "Table_Canada",
    "AUS": "Table_Australia",
}

# --------------------------------------------------------------------------
# Source systems
# --------------------------------------------------------------------------
PROFILE_SOURCE_SYSTEM = "SKYPOINTS_PROFILE"

# Regional extracts shipped with the assessment. Each one has its own column
# names and date layout, and no country column (the country is implied by the
# file), so a small mapping normalises them into the canonical record.
COUNTRY_EXTRACTS: dict[str, dict] = {
    "IND.csv": {
        "country": "IND",
        "source_system": "EXTRACT_IND",
        "columns": {
            "ID": "member_id",
            "Name": "member_name",
            "DOB": "dob",
            "TierCode": "tier_code",
            "EnrollmentDate": "enrollment_date",
            "Individual or Corporate": "member_type",
            "Flight Date": "last_flight_date",
        },
        "date_formats": {
            "dob": "M/D/YYYY",
            "enrollment_date": "M/D/YYYY",
            "last_flight_date": "M/D/YYYY",
        },
    },
    "USA.csv": {
        "country": "USA",
        "source_system": "EXTRACT_USA",
        "columns": {
            "ID": "member_id",
            "Name": "member_name",
            "TierCode": "tier_code",
            "EnrollmentDate": "enrollment_date",
            "FlightDate": "last_flight_date",
        },
        # Stored as numbers upstream, so January-September lost the leading 0
        # (6152022 == 06152022 == 2022-06-15).
        "date_formats": {
            "enrollment_date": "MMDDYYYY",
            "last_flight_date": "MMDDYYYY",
        },
    },
    "AUS.xlsx": {
        "country": "AUS",
        "source_system": "EXTRACT_AUS",
        "columns": {
            "Unique ID": "member_id",
            "Member Name": "member_name",
            "Tier Type": "tier_code",
            "Date of Birth": "dob",
            "Date of Enrollment": "enrollment_date",
            "Date of Flight": "last_flight_date",
        },
        "date_formats": {
            "dob": "YYYY-MM-DD",
            "enrollment_date": "YYYY-MM-DD",
            "last_flight_date": "YYYY-MM-DD",
        },
    },
}

# --------------------------------------------------------------------------
# Redemption feed
# --------------------------------------------------------------------------
VALID_REDEMPTION_STATUSES: frozenset[str] = frozenset(
    {"COMPLETED", "PENDING", "CANCELLED", "FAILED", "REVERSED"}
)
