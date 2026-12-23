"""Partner redemption feed: parse the nested JSON into one row per transaction,
validate it, and join it back to the member profile."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from . import config
from .dates import DateParseError, parse_date
from .models import ERROR, INFO, WARN, Issue, MemberRecord


@dataclass
class RedemptionRow:
    member_id: str
    feed_date: date
    txn_id: str
    txn_date: date
    partner: str | None
    miles_redeemed: int
    status: str | None
    source_file: str
    document_index: int
    item_index: int


def load_feed_documents(path: Path) -> list[Any]:
    """Accept a single JSON object, a JSON array of objects, or NDJSON."""
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return data if isinstance(data, list) else [data]


def flatten_redemptions(documents: Iterable[Any], source_file: str) -> tuple[list[RedemptionRow], list[Issue]]:
    rows: list[RedemptionRow] = []
    issues: list[Issue] = []

    def add(severity: str, rule: str, message: str, doc: int, field: str = "", value: Any = "",
            key: str = "") -> None:
        issues.append(Issue(severity=severity, rule=rule, message=message, source_file=source_file,
                            row_number=doc, field=field, value="" if value is None else str(value),
                            record_key=key))

    for doc_index, doc in enumerate(documents, start=1):
        if not isinstance(doc, dict):
            add(ERROR, "REDEMPTION_DOC_INVALID", "Feed element is not a JSON object", doc_index)
            continue

        member_id = _text(doc.get("member_id"))
        feed_date = _date(doc.get("feed_date"))
        items = doc.get("redemptions")
        doc_ok = True
        if member_id is None:
            add(ERROR, "MANDATORY_FIELD_MISSING", "member_id is mandatory", doc_index, "member_id")
            doc_ok = False
        if feed_date is None:
            add(ERROR, "INVALID_DATE", "feed_date missing or not YYYYMMDD", doc_index, "feed_date",
                doc.get("feed_date"), member_id or "")
            doc_ok = False
        if not isinstance(items, list):
            add(ERROR, "REDEMPTION_DOC_INVALID", "'redemptions' must be an array", doc_index, "redemptions",
                key=member_id or "")
            doc_ok = False
        if not doc_ok:
            continue
        if not items:
            add(INFO, "REDEMPTIONS_EMPTY", "Document has no redemption transactions", doc_index,
                key=member_id)

        for item_index, item in enumerate(items, start=1):
            where = f"redemptions[{item_index}]"
            if not isinstance(item, dict):
                add(ERROR, "REDEMPTION_TXN_INVALID", f"{where} is not a JSON object", doc_index, key=member_id)
                continue
            txn_id = _text(item.get("txn_id"))
            txn_date = _date(item.get("txn_date"))
            miles = item.get("miles_redeemed")
            status = _text(item.get("status"))
            status = status.upper() if status else None
            partner = _text(item.get("partner"))

            row_errors = False
            if txn_id is None:
                add(ERROR, "MANDATORY_FIELD_MISSING", f"{where}.txn_id is mandatory", doc_index, "txn_id",
                    key=member_id)
                row_errors = True
            if txn_date is None:
                add(ERROR, "INVALID_DATE", f"{where}.txn_date missing or not YYYYMMDD", doc_index, "txn_date",
                    item.get("txn_date"), member_id)
                row_errors = True
            if isinstance(miles, bool) or not isinstance(miles, int) or miles < 0:
                add(ERROR, "MILES_INVALID", f"{where}.miles_redeemed must be a non-negative integer",
                    doc_index, "miles_redeemed", miles, member_id)
                row_errors = True
            if row_errors:
                continue

            if status is None or status not in config.VALID_REDEMPTION_STATUSES:
                add(WARN, "STATUS_UNKNOWN", f"{where}.status '{status}' is not a known status", doc_index,
                    "status", status, member_id)
            if partner is None:
                add(WARN, "PARTNER_MISSING", f"{where}.partner is empty", doc_index, "partner", key=member_id)
            if txn_date > feed_date:
                add(WARN, "TXN_AFTER_FEED_DATE", f"{where}.txn_date {txn_date} is after feed_date {feed_date}",
                    doc_index, "txn_date", txn_date.isoformat(), member_id)

            rows.append(RedemptionRow(member_id, feed_date, txn_id, txn_date, partner, miles, status,
                                      source_file, doc_index, item_index))
    return rows, issues


def deduplicate_transactions(rows: list[RedemptionRow]) -> tuple[list[RedemptionRow], list[Issue]]:
    """txn_id is the natural key; a re-sent transaction keeps its latest version
    (latest feed_date, then latest position in the feed)."""
    latest: dict[str, RedemptionRow] = {}
    for row in rows:
        current = latest.get(row.txn_id)
        if current is None or (row.feed_date, row.document_index, row.item_index) >= (
                current.feed_date, current.document_index, current.item_index):
            latest[row.txn_id] = row
    issues = [
        Issue(severity=INFO, rule="DUPLICATE_TXN_SUPERSEDED", source_file=r.source_file,
              row_number=r.document_index, field="txn_id", value=r.txn_id, record_key=r.member_id,
              message="Transaction re-sent; the latest version was kept")
        for r in rows if latest[r.txn_id] is not r
    ]
    kept = sorted(latest.values(), key=lambda r: (r.member_id, r.txn_date, r.txn_id))
    return kept, issues


def check_orphans(rows: list[RedemptionRow], members: Iterable[MemberRecord]) -> list[Issue]:
    known = {m.member_id for m in members if m.source_system == config.PROFILE_SOURCE_SYSTEM}
    return [
        Issue(severity=WARN, rule="ORPHAN_REDEMPTION", source_file=r.source_file, row_number=r.document_index,
              field="member_id", value=r.member_id, record_key=r.member_id,
              message=f"Transaction {r.txn_id} refers to a member_id not present in the member profile")
        for r in rows if r.member_id not in known
    ]


def summarise_by_member(rows: list[RedemptionRow], members: Iterable[MemberRecord]) -> list[dict[str, Any]]:
    """LEFT JOIN current members -> redemptions on Member_Id.

    The redemption feed uses the SkyPoints profile Member_Id, so only members
    whose current record comes from the profile feed can match; regional extract
    IDs (1, 2, 3 ...) are local to their source and are never joined.
    """
    by_member: dict[str, list[RedemptionRow]] = defaultdict(list)
    for row in rows:
        by_member[row.member_id].append(row)

    summary = []
    for m in sorted(members, key=lambda r: (r.country_code, r.member_key)):
        txns = by_member.get(m.member_id, []) if m.source_system == config.PROFILE_SOURCE_SYSTEM else []
        summary.append({
            "member_name": m.member_name,
            "member_id": m.member_id,
            "country_code": m.country_code,
            "target_table": config.COUNTRY_TABLES[m.country_code],
            "txn_count": len(txns),
            "completed_miles": sum(t.miles_redeemed for t in txns if t.status == "COMPLETED"),
            "pending_miles": sum(t.miles_redeemed for t in txns if t.status == "PENDING"),
            "last_redemption_date": max((t.txn_date for t in txns), default=None),
        })
    return summary


def _text(value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list, bool)):
        return None
    text = str(value).strip()
    return text or None


def _date(value: Any) -> date | None:
    text = _text(value)
    if text is None:
        return None
    try:
        return parse_date(text, "YYYYMMDD")
    except DateParseError:
        return None
