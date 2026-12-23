"""Latest-record-wins resolution and the per-country split."""

from __future__ import annotations

from datetime import date

from . import config
from .models import INFO, Issue, MemberRecord


def recency_key(rec: MemberRecord) -> tuple:
    """Ordering used to decide which record of a member is the latest.

    1. Last flight date - the most recent activity tells us where the member is now.
    2. File business date - a newer extract beats an older one.
    3. Enrollment date.
    4. Load sequence - a later row in the load wins a full tie.
    Missing dates sort lowest.
    """
    return (
        rec.last_flight_date or date.min,
        rec.file_business_date or date.min,
        rec.enrollment_date or date.min,
        rec.load_sequence,
    )


def resolve_latest(records: list[MemberRecord]) -> tuple[dict[str, MemberRecord], list[Issue]]:
    """Keep exactly one record per key column value (latest record wins).

    If the winning record is in a different country than an older one, the
    member has moved: they appear only in the new country's table.
    """
    winners: dict[str, MemberRecord] = {}
    for rec in records:
        current = winners.get(rec.member_key)
        if current is None or recency_key(rec) > recency_key(current):
            winners[rec.member_key] = rec

    issues: list[Issue] = []
    for rec in records:
        winner = winners[rec.member_key]
        if winner is rec:
            continue
        moved = winner.country_code != rec.country_code
        detail = (f"member moved {rec.country_code} -> {winner.country_code}; " if moved else "")
        issues.append(Issue(
            severity=INFO,
            rule="MEMBER_MOVED_COUNTRY" if moved else "DUPLICATE_SUPERSEDED",
            source_file=rec.source_file,
            row_number=rec.row_number,
            field=config.KEY_FIELD,
            value=rec.member_name,
            record_key=rec.member_name,
            message=(f"{detail}superseded by {winner.source_file} row {winner.row_number} "
                     f"(last flight {winner.last_flight_date})"),
        ))
    return winners, issues


def split_by_country(winners: dict[str, MemberRecord]) -> dict[str, list[MemberRecord]]:
    """Route each current member to its country table. Every configured table is
    returned, even when empty, so downstream loads are idempotent."""
    tables: dict[str, list[MemberRecord]] = {name: [] for name in config.COUNTRY_TABLES.values()}
    for rec in winners.values():
        tables[config.COUNTRY_TABLES[rec.country_code]].append(rec)
    for rows in tables.values():
        rows.sort(key=lambda r: (r.member_key, r.member_id))
    return tables
