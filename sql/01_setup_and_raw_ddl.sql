-- =============================================================================
-- 01. Database objects and RAW / LANDING layer (Snowflake)
-- =============================================================================
-- Layers
--   RAW      exactly what the source sent (no typing, nothing lost, replayable)
--   STAGING  parsed, typed, validated, derived columns (Age, Stale_Member)
--   CORE     current member per country (latest record wins) + redemptions
--   DQ       data-quality results and rejected records
-- =============================================================================

CREATE DATABASE IF NOT EXISTS SKYPOINTS;
USE DATABASE SKYPOINTS;

CREATE SCHEMA IF NOT EXISTS RAW;
CREATE SCHEMA IF NOT EXISTS STAGING;
CREATE SCHEMA IF NOT EXISTS CORE;
CREATE SCHEMA IF NOT EXISTS DQ;

-- -----------------------------------------------------------------------------
-- File formats
-- -----------------------------------------------------------------------------
-- The profile file is loaded one line per row (FIELD_DELIMITER = NONE).
-- Splitting happens in SQL against the file's own |H| header, so a file whose
-- header omits a column (the sample has no Post_Code) or orders columns
-- differently still lands in the right columns, and a malformed line is kept
-- for the reject table instead of failing the COPY.
CREATE FILE FORMAT IF NOT EXISTS RAW.FF_MEMBER_PROFILE_LINE
    TYPE = CSV
    FIELD_DELIMITER = NONE
    RECORD_DELIMITER = '\n'
    SKIP_HEADER = 0
    SKIP_BLANK_LINES = TRUE
    ENCODING = 'UTF8'
    FIELD_OPTIONALLY_ENCLOSED_BY = NONE
    ESCAPE_UNENCLOSED_FIELD = NONE;

CREATE FILE FORMAT IF NOT EXISTS RAW.FF_REDEMPTION_JSON
    TYPE = JSON
    STRIP_OUTER_ARRAY = TRUE      -- accepts one object, an array of objects, or NDJSON
    STRIP_NULL_VALUES = FALSE;

-- -----------------------------------------------------------------------------
-- Stage (internal for the demo; in production an external stage on S3/ADLS/GCS
-- created with a STORAGE INTEGRATION, fed by the source system)
-- -----------------------------------------------------------------------------
CREATE STAGE IF NOT EXISTS RAW.SKYPOINTS_LANDING
    DIRECTORY = (ENABLE = TRUE)
    COMMENT = 'Daily SkyPoints feeds: SKYPOINTS_MEMBERS_YYYYMMDD.txt and SKYPOINTS_REDEMPTIONS_YYYYMMDD.json';

-- -----------------------------------------------------------------------------
-- RAW / LANDING tables
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS RAW.MEMBER_PROFILE_RAW (
    RAW_LINE            VARCHAR         COMMENT 'Complete source line, untouched',
    SOURCE_FILE         VARCHAR         NOT NULL,
    SOURCE_ROW_NUMBER   NUMBER(18,0)    NOT NULL,
    FILE_LAST_MODIFIED  TIMESTAMP_NTZ,
    LOAD_TS             TIMESTAMP_LTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
CLUSTER BY (SOURCE_FILE)
COMMENT = 'Landing table for the pipe-delimited member profile feed (one row per file line)';

CREATE TABLE IF NOT EXISTS RAW.REDEMPTION_FEED_RAW (
    PAYLOAD             VARIANT         NOT NULL COMMENT 'One member document from the partner feed',
    SOURCE_FILE         VARCHAR         NOT NULL,
    SOURCE_ROW_NUMBER   NUMBER(18,0)    NOT NULL,
    FILE_LAST_MODIFIED  TIMESTAMP_NTZ,
    LOAD_TS             TIMESTAMP_LTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
CLUSTER BY (SOURCE_FILE)
COMMENT = 'Landing table for the semi-structured partner redemption feed';

-- File-level audit: one row per file, used for idempotency and reconciliation.
CREATE TABLE IF NOT EXISTS RAW.FILE_AUDIT (
    SOURCE_FILE         VARCHAR         NOT NULL,
    FEED_TYPE           VARCHAR(20)     NOT NULL,     -- MEMBER_PROFILE | REDEMPTION
    FILE_BUSINESS_DATE  DATE,
    ROWS_LOADED         NUMBER(18,0),
    BATCH_ID            VARCHAR(36),
    STATUS              VARCHAR(20)     NOT NULL,     -- LANDED | PROCESSED | REJECTED
    STATUS_REASON       VARCHAR,
    LOAD_TS             TIMESTAMP_LTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP(),
    PRIMARY KEY (SOURCE_FILE)
);
