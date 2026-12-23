-- =============================================================================
-- 05. Parse landed profile lines into named columns (one batch)
-- =============================================================================
USE DATABASE SKYPOINTS;

-- Batch parameters (one batch = every file currently in status LANDED)
SET BATCH_ID   = UUID_STRING();
SET AS_OF_DATE = TO_CHAR(CURRENT_DATE(), 'YYYY-MM-DD');   -- business date for Age / Stale_Member

-- -----------------------------------------------------------------------------
-- Helper functions (same rules as src/skypoints_etl/dates.py and validation.py)
-- -----------------------------------------------------------------------------
-- Trim; empty string and the literal 'NULL' become NULL
CREATE OR REPLACE FUNCTION STAGING.CLEAN(V VARCHAR)
RETURNS VARCHAR
AS
$$
    IFF(UPPER(TRIM(V)) IN ('', 'NULL'), NULL, TRIM(V))
$$;

-- Strict YYYYMMDD -> DATE (NULL when not exactly 8 digits or not a real date)
CREATE OR REPLACE FUNCTION STAGING.PARSE_YYYYMMDD(V VARCHAR)
RETURNS DATE
AS
$$
    IFF(RLIKE(V, '[0-9]{8}'), TRY_TO_DATE(V, 'YYYYMMDD'), NULL)
$$;

-- Strict MMDDYYYY -> DATE. 7 digits = month < 10 whose leading zero was lost
-- through numeric storage (3051985 -> 03051985); this padding is unambiguous.
CREATE OR REPLACE FUNCTION STAGING.PARSE_MMDDYYYY(V VARCHAR)
RETURNS DATE
AS
$$
    CASE
        WHEN RLIKE(V, '[0-9]{8}') THEN TRY_TO_DATE(V, 'MMDDYYYY')
        WHEN RLIKE(V, '[0-9]{7}') THEN TRY_TO_DATE('0' || V, 'MMDDYYYY')
    END
$$;

-- Business key built from the spec's key column (Member Name)
CREATE OR REPLACE FUNCTION STAGING.MEMBER_KEY(NAME VARCHAR)
RETURNS VARCHAR
AS
$$
    UPPER(REGEXP_REPLACE(TRIM(NAME), '\\s+', ' '))
$$;

-- -----------------------------------------------------------------------------
-- Header-driven split.
-- Each line looks like |D|Elena|223457|...  ->  SPLIT gives ['', 'D', 'Elena', ...]
-- PARTS[1] is the record type, fields start at index 2. Every value is looked
-- up by the position of its column name in the same file's |H| record, so a
-- missing column (Post_Code in the sample) becomes NULL instead of shifting
-- every following column.
-- -----------------------------------------------------------------------------
INSERT INTO STAGING.MEMBER_PROFILE_PARSED (
    BATCH_ID, SOURCE_FILE, SOURCE_ROW_NUMBER, FILE_BUSINESS_DATE, RECORD_TYPE, FIELD_COUNT, HEADER_FIELD_COUNT,
    MEMBER_NAME, MEMBER_ID, ENROLLMENT_DATE, LAST_FLIGHT_DATE, TIER_CODE, AGENT_NAME, STATE, COUNTRY,
    POST_CODE, DOB, IS_ACTIVE, RAW_LINE
)
WITH lines AS (
    SELECT r.SOURCE_FILE,
           r.SOURCE_ROW_NUMBER,
           a.FILE_BUSINESS_DATE,
           REPLACE(r.RAW_LINE, '\r', '')                                    AS LINE,
           SPLIT(REPLACE(r.RAW_LINE, '\r', ''), '|')                        AS PARTS,
           UPPER(TRIM(SPLIT_PART(REPLACE(r.RAW_LINE, '\r', ''), '|', 2)))   AS RECORD_TYPE
    FROM RAW.MEMBER_PROFILE_RAW r
    JOIN RAW.FILE_AUDIT a
      ON a.SOURCE_FILE = r.SOURCE_FILE
     AND a.FEED_TYPE   = 'MEMBER_PROFILE'
     AND a.STATUS      = 'LANDED'
    WHERE TRIM(REPLACE(r.RAW_LINE, '\r', '')) <> ''
),
hdr AS (
    SELECT SOURCE_FILE,
           ARRAY_SLICE(SPLIT(UPPER(REPLACE(LINE, ' ', '')), '|'), 2, ARRAY_SIZE(PARTS)) AS COLS
    FROM lines
    WHERE RECORD_TYPE = 'H'
    QUALIFY ROW_NUMBER() OVER (PARTITION BY SOURCE_FILE ORDER BY SOURCE_ROW_NUMBER) = 1
),
dtl AS (
    SELECT l.*, ARRAY_SLICE(l.PARTS, 2, ARRAY_SIZE(l.PARTS)) AS FIELDS
    FROM lines l
    WHERE l.RECORD_TYPE NOT IN ('H', 'T')
)
SELECT
    $BATCH_ID,
    d.SOURCE_FILE,
    d.SOURCE_ROW_NUMBER,
    d.FILE_BUSINESS_DATE,
    d.RECORD_TYPE,
    ARRAY_SIZE(d.FIELDS),
    ARRAY_SIZE(h.COLS),
    GET(d.FIELDS, ARRAY_POSITION('MEMBER_NAME'::VARIANT,      h.COLS))::VARCHAR,
    GET(d.FIELDS, ARRAY_POSITION('MEMBER_ID'::VARIANT,        h.COLS))::VARCHAR,
    GET(d.FIELDS, ARRAY_POSITION('ENROLLMENT_DATE'::VARIANT,  h.COLS))::VARCHAR,
    GET(d.FIELDS, ARRAY_POSITION('LAST_FLIGHT_DATE'::VARIANT, h.COLS))::VARCHAR,
    GET(d.FIELDS, ARRAY_POSITION('TIER_CODE'::VARIANT,        h.COLS))::VARCHAR,
    GET(d.FIELDS, ARRAY_POSITION('AGENT_NAME'::VARIANT,       h.COLS))::VARCHAR,
    GET(d.FIELDS, ARRAY_POSITION('STATE'::VARIANT,            h.COLS))::VARCHAR,
    GET(d.FIELDS, ARRAY_POSITION('COUNTRY'::VARIANT,          h.COLS))::VARCHAR,
    GET(d.FIELDS, ARRAY_POSITION('POST_CODE'::VARIANT,        h.COLS))::VARCHAR,
    GET(d.FIELDS, ARRAY_POSITION('DOB'::VARIANT,              h.COLS))::VARCHAR,
    GET(d.FIELDS, ARRAY_POSITION('IS_ACTIVE'::VARIANT,        h.COLS))::VARCHAR,
    d.LINE
FROM dtl d
LEFT JOIN hdr h ON h.SOURCE_FILE = d.SOURCE_FILE;    -- no header -> HEADER_FIELD_COUNT NULL -> rejected

-- Typed view over the parsed rows: one place where text becomes dates/codes.
CREATE OR REPLACE VIEW STAGING.V_MEMBER_PROFILE_TYPED AS
SELECT
    p.BATCH_ID,
    p.SOURCE_FILE,
    p.SOURCE_ROW_NUMBER,
    p.FILE_BUSINESS_DATE,
    p.RECORD_TYPE,
    p.FIELD_COUNT,
    p.HEADER_FIELD_COUNT,
    p.RAW_LINE,
    STAGING.CLEAN(p.MEMBER_NAME)                                      AS MEMBER_NAME,
    STAGING.MEMBER_KEY(STAGING.CLEAN(p.MEMBER_NAME))                  AS MEMBER_KEY,
    STAGING.CLEAN(p.MEMBER_ID)                                        AS MEMBER_ID,
    STAGING.CLEAN(p.ENROLLMENT_DATE)                                  AS ENROLLMENT_DATE_TXT,
    STAGING.CLEAN(p.LAST_FLIGHT_DATE)                                 AS LAST_FLIGHT_DATE_TXT,
    STAGING.CLEAN(p.DOB)                                              AS DOB_TXT,
    STAGING.PARSE_YYYYMMDD(STAGING.CLEAN(p.ENROLLMENT_DATE))          AS ENROLLMENT_DATE,
    STAGING.PARSE_YYYYMMDD(STAGING.CLEAN(p.LAST_FLIGHT_DATE))         AS LAST_FLIGHT_DATE,
    STAGING.PARSE_MMDDYYYY(STAGING.CLEAN(p.DOB))                      AS DOB,
    UPPER(STAGING.CLEAN(p.TIER_CODE))                                 AS TIER_CODE,
    STAGING.CLEAN(p.AGENT_NAME)                                       AS AGENT_NAME,
    UPPER(STAGING.CLEAN(p.STATE))                                     AS STATE,
    STAGING.CLEAN(p.COUNTRY)                                          AS COUNTRY_RAW,
    cr.COUNTRY_CODE                                                   AS COUNTRY_CODE,
    STAGING.CLEAN(p.POST_CODE)                                        AS POST_CODE,
    UPPER(STAGING.CLEAN(p.IS_ACTIVE))                                 AS IS_ACTIVE
FROM STAGING.MEMBER_PROFILE_PARSED p
LEFT JOIN CORE.COUNTRY_ROUTING cr
       ON cr.SOURCE_COUNTRY_CODE = UPPER(STAGING.CLEAN(p.COUNTRY))
      AND cr.IS_ACTIVE;

-- Working copy of this batch used by validation (06) and staging load (07)
CREATE OR REPLACE TEMPORARY TABLE STAGING.TMP_MEMBER_BATCH AS
SELECT * FROM STAGING.V_MEMBER_PROFILE_TYPED WHERE BATCH_ID = $BATCH_ID;
