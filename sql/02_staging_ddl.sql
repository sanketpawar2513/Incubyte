-- =============================================================================
-- 02. STAGING layer
-- =============================================================================
USE DATABASE SKYPOINTS;

-- Parsed (still text) detail records of one batch: the input to validation.
-- Columns are located by name using the file's own |H| header.
CREATE TABLE IF NOT EXISTS STAGING.MEMBER_PROFILE_PARSED (
    BATCH_ID            VARCHAR(36)     NOT NULL,
    SOURCE_FILE         VARCHAR         NOT NULL,
    SOURCE_ROW_NUMBER   NUMBER(18,0)    NOT NULL,
    FILE_BUSINESS_DATE  DATE,
    RECORD_TYPE         VARCHAR(1),
    FIELD_COUNT         NUMBER(5,0),
    HEADER_FIELD_COUNT  NUMBER(5,0),
    MEMBER_NAME         VARCHAR,
    MEMBER_ID           VARCHAR,
    ENROLLMENT_DATE     VARCHAR,
    LAST_FLIGHT_DATE    VARCHAR,
    TIER_CODE           VARCHAR,
    AGENT_NAME          VARCHAR,
    STATE               VARCHAR,
    COUNTRY             VARCHAR,
    POST_CODE           VARCHAR,
    DOB                 VARCHAR,
    IS_ACTIVE           VARCHAR,
    RAW_LINE            VARCHAR
);

-- Typed, validated staging table with derived columns.
-- One row per accepted source record (duplicates are kept here; the
-- latest-record-wins rule is applied on the way to CORE).
CREATE TABLE IF NOT EXISTS STAGING.MEMBER_PROFILE_STG (
    MEMBER_KEY              VARCHAR(255)    NOT NULL COMMENT 'Key column: UPPER(TRIM(Member_Name)), whitespace collapsed',
    MEMBER_NAME             VARCHAR(255)    NOT NULL,
    MEMBER_ID               VARCHAR(18)     NOT NULL,
    ENROLLMENT_DATE         DATE            NOT NULL,
    LAST_FLIGHT_DATE        DATE,
    TIER_CODE               VARCHAR(5),
    AGENT_NAME              VARCHAR(255),
    STATE                   VARCHAR(5),
    COUNTRY_RAW             VARCHAR(5)      COMMENT 'Country exactly as sent (USA, PHIL, AU ...)',
    COUNTRY_CODE            VARCHAR(3)      NOT NULL COMMENT 'ISO 3166-1 alpha-3 after normalisation',
    POST_CODE               VARCHAR(5)      COMMENT 'Digits only; kept as text so leading zeros survive',
    DOB                     DATE,
    IS_ACTIVE               VARCHAR(1),
    -- derived
    AGE                     NUMBER(3,0)     COMMENT 'Completed years on AS_OF_DATE',
    DAYS_SINCE_LAST_FLIGHT  NUMBER(9,0),
    STALE_MEMBER            BOOLEAN         NOT NULL COMMENT 'TRUE when days since last flight > 90 (or never flown)',
    AS_OF_DATE              DATE            NOT NULL,
    -- lineage
    SOURCE_SYSTEM           VARCHAR(30)     NOT NULL,
    SOURCE_FILE             VARCHAR         NOT NULL,
    SOURCE_ROW_NUMBER       NUMBER(18,0)    NOT NULL,
    FILE_BUSINESS_DATE      DATE,
    BATCH_ID                VARCHAR(36)     NOT NULL,
    LOAD_TS                 TIMESTAMP_LTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
CLUSTER BY (FILE_BUSINESS_DATE, COUNTRY_CODE);

-- Flattened redemption transactions of one batch (before dedup into CORE).
CREATE TABLE IF NOT EXISTS STAGING.REDEMPTION_TXN_STG (
    BATCH_ID            VARCHAR(36)     NOT NULL,
    MEMBER_ID           VARCHAR(18),
    FEED_DATE_RAW       VARCHAR,
    FEED_DATE           DATE,
    REDEMPTIONS_TYPE    VARCHAR(20)     COMMENT 'TYPEOF(payload:redemptions); must be ARRAY',
    TXN_ID              VARCHAR(30),
    TXN_DATE_RAW        VARCHAR,
    TXN_DATE            DATE,
    PARTNER             VARCHAR(100),
    MILES_RAW           VARIANT,
    MILES_REDEEMED      NUMBER(18,0),
    STATUS              VARCHAR(20),
    SOURCE_FILE         VARCHAR         NOT NULL,
    SOURCE_ROW_NUMBER   NUMBER(18,0)    NOT NULL,
    ITEM_INDEX          NUMBER(9,0),
    LOAD_TS             TIMESTAMP_LTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP()
);
