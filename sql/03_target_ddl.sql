-- =============================================================================
-- 03. CORE (target) layer and DQ tables
-- =============================================================================
USE DATABASE SKYPOINTS;

-- -----------------------------------------------------------------------------
-- Country routing: source code -> ISO-3 code -> target table.
-- Adding a country = one INSERT here + one CREATE TABLE ... LIKE below.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS CORE.COUNTRY_ROUTING (
    SOURCE_COUNTRY_CODE VARCHAR(5)      NOT NULL,
    COUNTRY_CODE        VARCHAR(3)      NOT NULL,
    COUNTRY_NAME        VARCHAR(100)    NOT NULL,
    TARGET_TABLE        VARCHAR(100)    NOT NULL,
    IS_ACTIVE           BOOLEAN         NOT NULL DEFAULT TRUE,
    PRIMARY KEY (SOURCE_COUNTRY_CODE)
);

MERGE INTO CORE.COUNTRY_ROUTING t
USING (
    SELECT column1 AS SOURCE_COUNTRY_CODE, column2 AS COUNTRY_CODE, column3 AS COUNTRY_NAME, column4 AS TARGET_TABLE
    FROM VALUES
        ('USA',   'USA', 'United States', 'TABLE_USA'),
        ('US',    'USA', 'United States', 'TABLE_USA'),
        ('IND',   'IND', 'India',         'TABLE_INDIA'),
        ('IN',    'IND', 'India',         'TABLE_INDIA'),
        ('INDIA', 'IND', 'India',         'TABLE_INDIA'),
        ('PHL',   'PHL', 'Philippines',   'TABLE_PHILIPPINES'),
        ('PH',    'PHL', 'Philippines',   'TABLE_PHILIPPINES'),
        ('PHIL',  'PHL', 'Philippines',   'TABLE_PHILIPPINES'),
        ('CAN',   'CAN', 'Canada',        'TABLE_CANADA'),
        ('CA',    'CAN', 'Canada',        'TABLE_CANADA'),
        ('AUS',   'AUS', 'Australia',     'TABLE_AUSTRALIA'),
        ('AU',    'AUS', 'Australia',     'TABLE_AUSTRALIA')
) s
ON t.SOURCE_COUNTRY_CODE = s.SOURCE_COUNTRY_CODE
WHEN MATCHED THEN UPDATE SET
    t.COUNTRY_CODE = s.COUNTRY_CODE, t.COUNTRY_NAME = s.COUNTRY_NAME, t.TARGET_TABLE = s.TARGET_TABLE
WHEN NOT MATCHED THEN INSERT (SOURCE_COUNTRY_CODE, COUNTRY_CODE, COUNTRY_NAME, TARGET_TABLE)
    VALUES (s.SOURCE_COUNTRY_CODE, s.COUNTRY_CODE, s.COUNTRY_NAME, s.TARGET_TABLE);

-- -----------------------------------------------------------------------------
-- Current member, all countries: exactly one row per member key. This is the
-- single source of truth for "which country is this member in now"; the
-- country tables are kept in sync with it.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS CORE.MEMBER_CURRENT (
    MEMBER_KEY              VARCHAR(255)    NOT NULL,
    MEMBER_NAME             VARCHAR(255)    NOT NULL,
    MEMBER_ID               VARCHAR(18)     NOT NULL,
    ENROLLMENT_DATE         DATE            NOT NULL,
    LAST_FLIGHT_DATE        DATE,
    TIER_CODE               VARCHAR(5),
    AGENT_NAME              VARCHAR(255),
    STATE                   VARCHAR(5),
    COUNTRY_RAW             VARCHAR(5),
    COUNTRY_CODE            VARCHAR(3)      NOT NULL,
    POST_CODE               VARCHAR(5),
    DOB                     DATE,
    IS_ACTIVE               VARCHAR(1),
    AGE                     NUMBER(3,0),
    DAYS_SINCE_LAST_FLIGHT  NUMBER(9,0),
    STALE_MEMBER            BOOLEAN         NOT NULL,
    AS_OF_DATE              DATE            NOT NULL,
    SOURCE_SYSTEM           VARCHAR(30)     NOT NULL,
    SOURCE_FILE             VARCHAR         NOT NULL,
    SOURCE_ROW_NUMBER       NUMBER(18,0)    NOT NULL,
    FILE_BUSINESS_DATE      DATE,
    BATCH_ID                VARCHAR(36)     NOT NULL,
    UPDATED_TS              TIMESTAMP_LTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP(),
    PRIMARY KEY (MEMBER_KEY)
)
CLUSTER BY (COUNTRY_CODE);

-- -----------------------------------------------------------------------------
-- Country-specific target tables (same structure as MEMBER_CURRENT)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS CORE.TABLE_USA         LIKE CORE.MEMBER_CURRENT;
CREATE TABLE IF NOT EXISTS CORE.TABLE_INDIA       LIKE CORE.MEMBER_CURRENT;
CREATE TABLE IF NOT EXISTS CORE.TABLE_PHILIPPINES LIKE CORE.MEMBER_CURRENT;
CREATE TABLE IF NOT EXISTS CORE.TABLE_CANADA      LIKE CORE.MEMBER_CURRENT;
CREATE TABLE IF NOT EXISTS CORE.TABLE_AUSTRALIA   LIKE CORE.MEMBER_CURRENT;

-- Explicit form of one country table, for reference:
-- CREATE TABLE IF NOT EXISTS CORE.TABLE_INDIA (
--     MEMBER_KEY VARCHAR(255) NOT NULL, MEMBER_NAME VARCHAR(255) NOT NULL, MEMBER_ID VARCHAR(18) NOT NULL,
--     ENROLLMENT_DATE DATE NOT NULL, LAST_FLIGHT_DATE DATE, TIER_CODE VARCHAR(5), AGENT_NAME VARCHAR(255),
--     STATE VARCHAR(5), COUNTRY_RAW VARCHAR(5), COUNTRY_CODE VARCHAR(3) NOT NULL, POST_CODE VARCHAR(5),
--     DOB DATE, IS_ACTIVE VARCHAR(1), AGE NUMBER(3,0), DAYS_SINCE_LAST_FLIGHT NUMBER(9,0),
--     STALE_MEMBER BOOLEAN NOT NULL, AS_OF_DATE DATE NOT NULL, SOURCE_SYSTEM VARCHAR(30) NOT NULL,
--     SOURCE_FILE VARCHAR NOT NULL, SOURCE_ROW_NUMBER NUMBER(18,0) NOT NULL, FILE_BUSINESS_DATE DATE,
--     BATCH_ID VARCHAR(36) NOT NULL, UPDATED_TS TIMESTAMP_LTZ NOT NULL DEFAULT CURRENT_TIMESTAMP(),
--     PRIMARY KEY (MEMBER_KEY)
-- );

-- -----------------------------------------------------------------------------
-- Redemptions (flattened, one row per transaction, deduplicated on TXN_ID)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS CORE.REDEMPTION_TXN (
    TXN_ID              VARCHAR(30)     NOT NULL,
    MEMBER_ID           VARCHAR(18)     NOT NULL,
    TXN_DATE            DATE            NOT NULL,
    FEED_DATE           DATE            NOT NULL,
    PARTNER             VARCHAR(100),
    MILES_REDEEMED      NUMBER(18,0)    NOT NULL,
    STATUS              VARCHAR(20),
    SOURCE_FILE         VARCHAR         NOT NULL,
    BATCH_ID            VARCHAR(36)     NOT NULL,
    UPDATED_TS          TIMESTAMP_LTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP(),
    PRIMARY KEY (TXN_ID)
)
CLUSTER BY (TXN_DATE);

-- -----------------------------------------------------------------------------
-- Data quality
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS DQ.DQ_RESULTS (
    BATCH_ID            VARCHAR(36)     NOT NULL,
    FEED_TYPE           VARCHAR(20)     NOT NULL,   -- MEMBER_PROFILE | REDEMPTION
    SEVERITY            VARCHAR(5)      NOT NULL,   -- ERROR | WARN | INFO
    RULE_NAME           VARCHAR(50)     NOT NULL,
    SOURCE_FILE         VARCHAR,
    SOURCE_ROW_NUMBER   NUMBER(18,0),
    RECORD_KEY          VARCHAR(255),
    COLUMN_NAME         VARCHAR(50),
    COLUMN_VALUE        VARCHAR,
    MESSAGE             VARCHAR,
    CHECKED_TS          TIMESTAMP_LTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
CLUSTER BY (BATCH_ID);

CREATE TABLE IF NOT EXISTS DQ.MEMBER_PROFILE_REJECTS (
    BATCH_ID            VARCHAR(36)     NOT NULL,
    SOURCE_FILE         VARCHAR         NOT NULL,
    SOURCE_ROW_NUMBER   NUMBER(18,0)    NOT NULL,
    RAW_LINE            VARCHAR,
    ERROR_RULES         VARCHAR,
    REJECTED_TS         TIMESTAMP_LTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP()
);

CREATE TABLE IF NOT EXISTS DQ.REDEMPTION_REJECTS (
    BATCH_ID            VARCHAR(36)     NOT NULL,
    SOURCE_FILE         VARCHAR         NOT NULL,
    SOURCE_ROW_NUMBER   NUMBER(18,0)    NOT NULL,
    ITEM_INDEX          NUMBER(9,0),
    TXN_ID              VARCHAR,
    ERROR_RULES         VARCHAR,
    REJECTED_TS         TIMESTAMP_LTZ   NOT NULL DEFAULT CURRENT_TIMESTAMP()
);
