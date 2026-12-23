"""End-to-end local run: read -> validate -> stage -> latest-record-wins -> split,
plus the redemption feed. Mirrors the Snowflake SQL in ``sql/`` so the rules can
be demonstrated and unit-tested without a warehouse.

Usage:
    python -m skypoints_etl --input data/input --output data/output --as-of 2026-12-21
"""

from __future__ import annotations

import argparse
import logging
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Sequence

from . import config
from .models import ERROR, Issue, MemberRecord, RawRecord
from .readers import FileStructureError, read_country_extract, read_pipe_file
from .redemptions import (
    RedemptionRow,
    check_orphans,
    deduplicate_transactions,
    flatten_redemptions,
    load_feed_documents,
    summarise_by_member,
)
from .transform import resolve_latest, split_by_country
from .validation import check_member_id_consistency, validate_record
from . import writers

log = logging.getLogger("skypoints_etl")

PROFILE_PATTERN = "SKYPOINTS_MEMBERS_*.txt"
REDEMPTION_PATTERN = "SKYPOINTS_REDEMPTIONS_*.json"


def run(input_dir: Path, output_dir: Path, as_of: date) -> dict[str, Any]:
    issues: list[Issue] = []
    raw_records: list[RawRecord] = []
    files_read: list[str] = []
    files_failed: list[dict[str, str]] = []

    # ---- 1. Read (landing) -------------------------------------------------
    sources: list[tuple[Path, Any]] = [(p, None) for p in sorted(input_dir.glob(PROFILE_PATTERN))]
    sources += [(input_dir / name, spec) for name, spec in config.COUNTRY_EXTRACTS.items()
                if (input_dir / name).exists()]

    sequence = 0
    for path, spec in sources:
        try:
            result = read_pipe_file(path, sequence) if spec is None else read_country_extract(path, spec, sequence)
        except FileStructureError as exc:
            log.error("File rejected: %s", exc)
            files_failed.append({"file": path.name, "reason": str(exc)})
            issues.append(Issue(severity=ERROR, rule="FILE_REJECTED", source_file=path.name, message=str(exc)))
            continue
        files_read.append(path.name)
        raw_records.extend(result.records)
        issues.extend(result.issues)
        sequence += len(result.records)
        log.info("Read %-36s %4d records", path.name, len(result.records))

    # ---- 2. Validate + derive (staging) -----------------------------------
    staged: list[MemberRecord] = []
    rejects: list[tuple[RawRecord, list[Issue]]] = []
    for raw in raw_records:
        record, record_issues = validate_record(raw, as_of)
        issues.extend(record_issues)
        if record is None:
            rejects.append((raw, record_issues))
        else:
            staged.append(record)
    issues.extend(check_member_id_consistency(staged))

    # ---- 3. Latest record wins + split ------------------------------------
    winners, resolution_issues = resolve_latest(staged)
    issues.extend(resolution_issues)
    tables = split_by_country(winners)

    # ---- 4. Redemption feed -----------------------------------------------
    redemptions: list[RedemptionRow] = []
    for path in sorted(input_dir.glob(REDEMPTION_PATTERN)):
        try:
            documents = load_feed_documents(path)
        except ValueError as exc:
            files_failed.append({"file": path.name, "reason": f"invalid JSON: {exc}"})
            issues.append(Issue(severity=ERROR, rule="FILE_REJECTED", source_file=path.name,
                                message=f"invalid JSON: {exc}"))
            continue
        files_read.append(path.name)
        rows, feed_issues = flatten_redemptions(documents, path.name)
        redemptions.extend(rows)
        issues.extend(feed_issues)
        log.info("Read %-36s %4d transactions", path.name, len(rows))
    redemptions, dup_issues = deduplicate_transactions(redemptions)
    issues.extend(dup_issues)
    issues.extend(check_orphans(redemptions, staged))
    summary_rows = summarise_by_member(redemptions, winners.values())

    # ---- 5. Write outputs -------------------------------------------------
    output_dir.mkdir(parents=True, exist_ok=True)
    writers.write_members(output_dir / "staging_members.csv",
                          sorted(staged, key=lambda r: (r.source_file, r.row_number)))
    table_counts = {}
    for table, rows in tables.items():
        table_counts[table] = writers.write_members(output_dir / f"{table}.csv", rows)
    writers.write_rejects(output_dir / "rejected_records.csv", rejects)
    issues.sort(key=lambda i: (i.source_file, i.row_number or 0, i.severity, i.rule))
    writers.write_issues(output_dir / "data_quality_report.csv", issues)
    writers.write_redemptions(output_dir / "redemptions_flat.csv", redemptions)
    writers.write_csv(output_dir / "member_redemption_summary.csv",
                      ["member_name", "member_id", "country_code", "target_table", "txn_count",
                       "completed_miles", "pending_miles", "last_redemption_date"], summary_rows)

    summary = {
        "as_of_date": as_of,
        "files_read": files_read,
        "files_rejected": files_failed,
        "member_records_read": len(raw_records),
        "member_records_rejected": len(rejects),
        "member_records_staged": len(staged),
        "member_records_superseded": len(staged) - len(winners),
        "current_members": len(winners),
        "country_tables": table_counts,
        "redemption_transactions": len(redemptions),
        "issues_by_severity": dict(sorted(Counter(i.severity for i in issues).items())),
        "issues_by_rule": dict(sorted(Counter(i.rule for i in issues).items())),
    }
    writers.write_json(output_dir / "run_summary.json", summary)
    return summary


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="SkyPoints member ETL (local reference run)")
    parser.add_argument("--input", type=Path, default=Path("data/input"), help="folder with the source files")
    parser.add_argument("--output", type=Path, default=Path("data/output"), help="folder for the results")
    parser.add_argument("--as-of", type=date.fromisoformat, default=date.today(),
                        help="business date for Age and Stale_Member (YYYY-MM-DD, default today)")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _parse_args(argv)
    if not args.input.is_dir():
        log.error("Input folder not found: %s", args.input)
        return 2
    summary = run(args.input, args.output, args.as_of)
    log.info("Staged %d, rejected %d, current members %d -> %s",
             summary["member_records_staged"], summary["member_records_rejected"],
             summary["current_members"], summary["country_tables"])
    return 1 if summary["files_rejected"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
