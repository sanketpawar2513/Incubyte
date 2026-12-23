# SkyPoints Member ETL

ETL for the SkyPoints airline loyalty program. It loads the daily member profile
flat file and the partner redemption JSON feed, validates them, derives `Age` and
`Stale_Member`, applies **latest record wins** when a member moves country, and
splits members into per-country target tables.

* **`sql/`** - the production implementation for Snowflake (DDL, load,
  transformation, validations, orchestration).
* **`src/skypoints_etl/`** - a Python reference implementation of the same
  rules. It runs the sample data end to end without a warehouse and is covered
  by unit tests.
* **`docs/DESIGN.md`** - architecture, decisions, data issues found, validation
  catalogue and scaling approach.

## Deliverables map

| # | Deliverable | Where |
|---|---|---|
| 1 | DDL for raw/landing, staging and country target tables | `sql/01_setup_and_raw_ddl.sql`, `sql/02_staging_ddl.sql`, `sql/03_target_ddl.sql` |
| 2 | Staging load with derived `Age` and `Stale_Member` (> 90 days since last flight) | `sql/05_parse_member_batch.sql`, `sql/07_load_staging.sql`, `src/skypoints_etl/dates.py` |
| 3 | Split into per-country tables with latest-record-wins | `sql/08_split_by_country.sql`, `src/skypoints_etl/transform.py` |
| 4 | Flatten the JSON redemption feed and join it to members | `sql/09_redemptions.sql`, `src/skypoints_etl/redemptions.py`, `docs/DESIGN.md` §5 |
| 5 | Data validations | `sql/06_member_validations.sql`, `sql/09_redemptions.sql`, `sql/11_dq_monitoring.sql`, `src/skypoints_etl/validation.py`, `docs/DESIGN.md` §4 |
| 6 | Live demonstration | "Live demo" below |

## Project layout

```
.
├── data/
│   ├── input/                  sample feeds (profile .txt, redemption .json, IND.csv, USA.csv, AUS.xlsx)
│   └── output/                 results of running the pipeline on the sample
├── docs/DESIGN.md
├── sql/                        Snowflake scripts, run in numeric order
├── src/skypoints_etl/
│   ├── config.py               layout, rules, country routing, extract mappings
│   ├── dates.py                strict date parsing, Age, Stale_Member
│   ├── readers.py              pipe file (|H|/|D|/|T|) and CSV/XLSX extract readers
│   ├── validation.py           record and dataset level data-quality rules
│   ├── transform.py            latest record wins, country split
│   ├── redemptions.py          JSON flattening, dedup, orphan check, member join
│   ├── writers.py              CSV/JSON output
│   └── pipeline.py             command-line entry point
└── tests/                      pytest suite (95 tests)
```

## Quick start

Requires Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

pytest                                                   # run the tests
skypoints-etl --input data/input --output data/output --as-of 2026-12-21
```

Without installing: `pip install -r requirements.txt`, then
`PYTHONPATH=src python -m skypoints_etl --input data/input --output data/output --as-of 2026-12-21`.

`--as-of` is the business date used for `Age` and `Stale_Member`; it defaults to
today. The committed outputs were produced with `--as-of 2026-12-21`.

## Output (sample data, as of 2026-12-21)

| File | Contents |
|---|---|
| `Table_USA.csv`, `Table_India.csv`, `Table_Philippines.csv`, `Table_Canada.csv`, `Table_Australia.csv` | Current members per country |
| `staging_members.csv` | Every accepted record with typed values and derived columns |
| `rejected_records.csv` | Records that failed an ERROR rule, with the raw record and reasons |
| `data_quality_report.csv` | Every rule hit: severity, rule, file, row, field, value, message |
| `redemptions_flat.csv` | Redemption feed flattened to one row per transaction |
| `member_redemption_summary.csv` | Members LEFT JOIN redemptions: completed / pending miles |
| `run_summary.json` | Counts per stage, per table and per rule |

| Table | Members |
|---|---|
| Table_USA | Elena, John, Sam |
| Table_India | Rahul, Ravi, Sameer, Vikas |
| Table_Philippines | Mateo |
| Table_Canada | Nora |
| Table_Australia | Cristina, Jacob, Mike |

14 records read → 1 rejected (Jonnathan, enrollment date `2021-13-13`) → 13 staged
→ 1 superseded (Mike moved USA → Australia; his AUS record has the later flight)
→ **12 current members**. Every member is stale because every last flight
is more than 90 days before the business date. Elena (223457) has 12,000 completed and
5,000 pending redeemed miles.

Issues reported: `PHIL` and `AU` are non-standard country codes, Member IDs `22345`
and `2256` are shorter than the file's 6-digit IDs, and Mike's move between countries.

## Running the SQL in Snowflake

Run the scripts in order in one session (worksheet, SnowSQL or Snowflake CLI):

1. `01`-`03` create the database, schemas, file formats, stage and all tables.
2. `PUT` the sample files to `@SKYPOINTS.RAW.SKYPOINTS_LANDING` (commands at the top of `04`), then run `04`.
3. `05` → `06` → `07` → `08`: parse, validate, stage, then latest-record-wins and country split.
4. `09`: redemption feed.
5. `11`: monitoring views and reconciliation checks. `10` is the production orchestration template
   (Snowpipe, streams, tasks).

## Live demo

1. `pytest -v` - rules and edge cases (strict dates, the leap-day age, the 90-day boundary, member move, trailer mismatch ...).
2. Run the pipeline and walk through `data/output`: country tables, rejected row, data-quality report.
3. Change the data and rerun, for example:
   * give Mike a newer flight date in `USA.csv` → he moves back to `Table_USA`;
   * change a country to `XX` → the row is rejected as `COUNTRY_UNMAPPED`;
   * add a re-sent transaction to the JSON feed with a later `feed_date` → the latest version is kept.
4. Same flow in Snowflake with the scripts in `sql/`.

## Assumptions

Listed with the reasoning in `docs/DESIGN.md` §2. The ones that most affect the result:

* Member Name is the key column (as specified), compared case-insensitively.
* "Latest" means latest last-flight date, then newer file.
* DOB in the profile file is MMDDYYYY.
* No flight on record counts as stale.
* Country codes are normalised to ISO-3.
