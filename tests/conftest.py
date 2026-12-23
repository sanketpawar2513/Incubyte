from datetime import date

import pytest

from skypoints_etl import config
from skypoints_etl.models import RawRecord

AS_OF = date(2026, 12, 21)


@pytest.fixture
def as_of() -> date:
    return AS_OF


@pytest.fixture
def make_raw():
    """Build a profile-feed RawRecord; keyword arguments override field values."""

    def _make(row_number: int = 2, file_business_date=date(2024, 1, 15), source_file="SKYPOINTS_MEMBERS_20240115.txt",
              structural_errors=None, load_sequence=None, **overrides):
        values = {
            "member_name": "Elena",
            "member_id": "223457",
            "enrollment_date": "20101012",
            "last_flight_date": "20121013",
            "tier_code": "GLD",
            "agent_name": "Sam",
            "state": "CA",
            "country": "USA",
            "dob": "03051985",
            "is_active": "A",
        }
        values.update(overrides)
        return RawRecord(
            source_system=config.PROFILE_SOURCE_SYSTEM,
            source_file=source_file,
            row_number=row_number,
            values=values,
            date_formats=dict(config.PIPE_DATE_FORMATS),
            file_business_date=file_business_date,
            load_sequence=row_number if load_sequence is None else load_sequence,
            structural_errors=list(structural_errors or []),
        )

    return _make
