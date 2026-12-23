# Design notes

## 1. Architecture

```
 Source system                     Snowflake
 ─────────────                     ──────────────────────────────────────────────────────────────
 SKYPOINTS_MEMBERS_YYYYMMDD.txt ─┐
                                 ├─► Stage ─► Snowpipe/COPY ─► RAW ─► STAGING ─► CORE ─► country tables
 SKYPOINTS_REDEMPTIONS_*.json  ──┘                              │        │         │
                                                                └────────┴─► DQ (results, rejects)
```

| Layer | Objects | Purpose |
|---|---|---|
| RAW | `MEMBER_PROFILE_RAW`, `REDEMPTION_FEED_RAW`, `FILE_AUDIT` | Exactly what was received: one row per file line / JSON document, with file name and row number. Nothing is typed, so nothing can fail or be lost at load time and every batch can be replayed. |
| STAGING | `MEMBER_PROFILE_PARSED`, `MEMBER_PROFILE_STG`, `REDEMPTION_TXN_STG` | Header-driven parsing, strict typing, validation, derived columns (`AGE`, `DAYS_SINCE_LAST_FLIGHT`, `STALE_MEMBER`). |
| CORE | `MEMBER_CURRENT`, `TABLE_USA`, `TABLE_INDIA`, `TABLE_PHILIPPINES`, `TABLE_CANADA`, `TABLE_AUSTRALIA`, `REDEMPTION_TXN`, views | One current row per member (latest record wins), routed to its country table; flattened redemptions and the member join. |
| DQ | `DQ_RESULTS`, `MEMBER_PROFILE_REJECTS`, `REDEMPTION_REJECTS`, monitoring views | Every rule hit with file and row, rejected rows, reconciliation. |

The Python package in `src/skypoints_etl` implements the same rules. It runs the
sample end to end without a warehouse, it is what the unit tests exercise, and it
is what the live demo uses.

## 2. Key decisions

| # | Decision | Why |
|---|---|---|
| 1 | **Key column = Member Name** (normalised: trimmed, whitespace collapsed, case-insensitive). Used for uniqueness and for latest-record-wins. | The spec marks Member Name as the only key column; Member ID is "N". The regional extracts reuse IDs 1, 2, 3 in every country, so the ID cannot identify a member across sources, while "Mike" appearing in USA and AUS is exactly the "moved country" case. In production I would ask for a global member identifier; the key is one setting (`config.KEY_FIELD`). |
| 2 | **Latest record** = latest `Last_Flight_Date`, then newer file business date, then enrollment date, then load order. | The most recent activity tells us where the member is now. Newer extracts break ties. Deterministic, so reruns give the same answer. |
| 3 | **A member lives in exactly one country table.** When the winner's country changes, the row is deleted from the old table and merged into the new one in one transaction. | Prevents double counting across countries. Post-load checks in `08_split_by_country.sql` prove it. |
| 4 | **Header-driven parsing** of the pipe file (columns located by the names in the `|H|` record). | The spec lists 11 detail columns including Post Code; the sample header and rows have 10 (no Post_Code). Positional parsing would shift every column after the gap. |
| 5 | **Country codes normalised to ISO 3166-1 alpha-3** through `COUNTRY_ROUTING` (`PHIL → PHL`, `AU → AUS`, `US → USA` ...). Unmapped or missing country = ERROR (cannot be routed). | The sample mixes ISO-3, ISO-2 and home-grown codes. A routing table means a new country is a data change, not a code change. |
| 6 | **DOB layout = MMDDYYYY.** A 7-digit value is left-padded with one zero. | `03051985` cannot be YYYYMMDD. The staging sample shows `3051985`: the leading zero was lost because the value was stored as a number. Only months 1-9 can produce 7 digits, so padding is unambiguous. The same applies to the USA extract (`6152022` = 2022-06-15, `1052022` = 2022-01-05). |
| 7 | **Age** = completed years on the business date; **Stale_Member** = days since last flight > 90, or no flight on record. | `DATEDIFF('year')` counts year boundaries, not birthdays. Exactly 90 days is not stale ("> 90"). A member who never flew has not flown in the last 90 days. |
| 8 | **Business date (`AS_OF_DATE`) is a parameter**, stored on every row. | Age and stale flags are reproducible for any rerun or backfill, instead of depending on the day the job happened to run. |
| 9 | **Post_Code kept as digits-only text** (spec says INT). | A numeric type drops leading zeros, which is the same defect the brief shows for DOB. The digits-only rule still applies. |
| 10 | **Severity model:** ERROR → reject table, WARN → load and report (invalid optional values become NULL, never guessed), INFO → informational. | Mandatory/unroutable problems stop a row, cosmetic problems do not stop the business. Every row is either staged or rejected, so counts always reconcile. |
| 11 | **Invalid file structure rejects the whole file** (no header, unknown header column, duplicate header, trailer count mismatch). | A partially loaded file is worse than a late file. |

## 3. Data issues found in the sample data

| Where | Issue | Handling |
|---|---|---|
| Spec vs file | Detail layout has 11 columns (incl. Post Code); header and rows have 10 | Header-driven parsing, Post_Code nullable |
| Spec | Key column is Member Name, Member ID is not a key | Followed the spec; documented risk; `MEMBER_ID_SHARED` check |
| Profile file | Country codes `PHIL` and `AU` are not ISO-3 (others are) | Normalised, `COUNTRY_CODE_NON_STANDARD` WARN |
| Profile file | Member IDs `22345` and `2256` are shorter than the 6-digit IDs around them | `MEMBER_ID_LENGTH_ANOMALY` WARN (possible truncation) |
| Profile file | DOB uses MMDDYYYY while other dates use YYYYMMDD | Per-field date layout |
| Staging sample | DOB shown as `3051985` (leading zero lost, numeric column) | DATE column; 7-digit repair rule |
| Staging sample | `Agent_Name` present in the file but blank in staging for 4 of 5 rows | `DQ.V_COLUMN_COMPLETENESS` compares source vs staging per column |
| Staging sample | Column header `County` instead of `Country` | Named `COUNTRY_RAW` / `COUNTRY_CODE` |
| Sample | All last-flight dates are years old | Every member is `STALE_MEMBER = Y` (expected, not a bug) |
| IND.csv | Dates as `M/D/YYYY`; extra column `Individual or Corporate` | Mapped to `MEMBER_TYPE` (I/C) instead of being dropped |
| USA.csv | Dates stored as numbers, leading zero lost (`6152022`); no DOB | 7-digit repair rule; DOB NULL, Age NULL |
| AUS.xlsx | DOB is the text `NULL`; enrollment date `2021-13-13` (month 13) | `NULL` → NULL; Jonnathan rejected (`INVALID_DATE` on a mandatory field) |
| All extracts | IDs 1, 2, 3 reused in every country | IDs treated as source-local; not used to join the redemption feed |
| USA.csv + AUS.xlsx | "Mike" in USA (last flight 2021-12-30) and AUS (2022-08-01) | Latest record wins → Table_Australia only; `MEMBER_MOVED_COUNTRY` INFO |

## 4. Validation catalogue

| Rule | Severity | Feed |
|---|---|---|
| `FILE_REJECTED` (no header, unknown / duplicate header column, mandatory column missing, trailer count mismatch, invalid JSON) | ERROR (file) | both |
| `STRUCTURE_INVALID` (field count ≠ header, detail before header, unknown record type) | ERROR | profile |
| `MANDATORY_FIELD_MISSING` (Member_Name, Member_Id, Enrollment_Date; member_id, txn_id) | ERROR | both |
| `FIELD_LENGTH_EXCEEDED` (lengths from the spec) | ERROR | profile |
| `INVALID_DATE` (mandatory → ERROR, optional → WARN and NULL) | ERROR / WARN | both |
| `COUNTRY_MISSING`, `COUNTRY_UNMAPPED` | ERROR | profile |
| `COUNTRY_CODE_NON_STANDARD` | WARN | profile |
| `TIER_CODE_UNKNOWN` (SLV/GLD/PLT), `ACTIVE_FLAG_UNKNOWN` (A/I), `MEMBER_TYPE_UNKNOWN` (I/C), `POST_CODE_NOT_NUMERIC` | WARN | profile |
| `ENROLLMENT_IN_FUTURE`, `FLIGHT_IN_FUTURE`, `FLIGHT_BEFORE_ENROLLMENT`, `DOB_AFTER_ENROLLMENT`, `AGE_OUT_OF_RANGE` (0-120) | WARN | profile |
| `MEMBER_ID_LENGTH_ANOMALY`, `MEMBER_ID_SHARED` (dataset level, per file) | WARN | profile |
| `MEMBER_MOVED_COUNTRY`, `DUPLICATE_SUPERSEDED` (key-column duplicates resolved) | INFO | profile |
| `REDEMPTION_DOC_INVALID`, `MILES_INVALID` (non-negative integer only) | ERROR | redemption |
| `STATUS_UNKNOWN`, `PARTNER_MISSING`, `TXN_AFTER_FEED_DATE`, `ORPHAN_REDEMPTION` | WARN | redemption |
| `DUPLICATE_TXN_SUPERSEDED`, `REDEMPTIONS_EMPTY` | INFO | redemption |
| Reconciliation: parsed = staged + rejected; one country table per member; country tables = `MEMBER_CURRENT`; PK uniqueness | check | both |

## 5. Redemption feed: flattening and joining back

* `RAW.REDEMPTION_FEED_RAW.PAYLOAD` (VARIANT) holds one document per member.
* `LATERAL FLATTEN(INPUT => PAYLOAD:redemptions, OUTER => TRUE)` produces one
  row per transaction. Document fields (`member_id`, `feed_date`) repeat on each
  row. `OUTER => TRUE` keeps documents with an empty or missing array so they
  are reported, not silently dropped.
* `miles_redeemed` is accepted only when `TYPEOF = 'INTEGER'` and ≥ 0
  (`"500"`, `12.5`, `true` are rejected, not cast).
* `TXN_ID` is the natural key. A re-sent transaction (e.g. PENDING → COMPLETED
  the next day) replaces the earlier version: latest `feed_date` wins.
* **Join back:** `REDEMPTION_TXN.MEMBER_ID = MEMBER_CURRENT.MEMBER_ID`, limited to
  members whose current record comes from the SkyPoints profile feed (the
  partner feed is keyed on that system's Member_Id; regional extract IDs are
  local). Views:
  * `CORE.V_MEMBER_REDEMPTIONS` - transaction grain enriched with member name,
    tier, country, stale flag.
  * `CORE.V_MEMBER_REDEMPTION_SUMMARY` - LEFT JOIN from members, so members
    without redemptions show zero; completed / pending miles, last redemption date.
  * `CORE.V_ORPHAN_REDEMPTIONS` - transactions with no matching member (the
    profile can arrive later, so this is a WARN, not a reject).

## 6. Scaling to billions of rows per day

* **Ingest:** files split into 100-250 MB compressed chunks; Snowpipe
  auto-ingest loads them in parallel as they arrive. COPY load metadata makes
  reloading the same file a no-op; `FILE_AUDIT` tracks each file's status.
* **Incremental only:** every step after RAW processes one batch (`BATCH_ID`,
  streams). The latest-record-wins step only compares the batch with the current
  rows of the same member keys, then MERGEs; it never rescans history.
* **Set-based SQL:** validations are single scans of the batch, no row-by-row
  procedural code. The only loop is over the handful of country tables.
* **Pruning:** RAW/STAGING clustered by file and business date, CORE by country.
* **Compute isolation:** a dedicated transform warehouse sized for the daily
  peak (multi-cluster if files arrive in bursts) that auto-suspends.
* **Alternative worth considering:** keep one physical `MEMBER_CURRENT`
  clustered by country and expose `TABLE_<COUNTRY>` as secure views. That
  removes the delete/merge per country and makes "member in two tables"
  impossible by construction. Physical tables were built here because the brief
  asks for country tables, and they can carry per-country access policies.

## 7. Regional extracts

`IND.csv`, `USA.csv` and `AUS.xlsx` have different column names, date layouts and
no country column. The Python adapters (`config.COUNTRY_EXTRACTS`) map each one
onto the canonical record, then the same validation and routing rules apply. In
Snowflake the clean approach is to have the source system deliver them in the
standard pipe layout (or to land them through the same adapter step), because
XLSX cannot be loaded with COPY.
