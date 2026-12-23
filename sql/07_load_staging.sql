-- =============================================================================
-- 07. Load STAGING.MEMBER_PROFILE_STG with derived columns (after 06)
-- =============================================================================
-- Age          = completed years between DOB and the business date
--                (DATEDIFF('year', ...) only counts year boundaries and would
--                 make someone born on 31-Dec one year old on 1-Jan)
-- Stale_Member = TRUE when days since Last_Flight_Date > 90, or never flown
-- =============================================================================
USE DATABASE SKYPOINTS;

INSERT INTO STAGING.MEMBER_PROFILE_STG (
    MEMBER_KEY, MEMBER_NAME, MEMBER_ID, ENROLLMENT_DATE, LAST_FLIGHT_DATE, TIER_CODE, AGENT_NAME, STATE,
    COUNTRY_RAW, COUNTRY_CODE, POST_CODE, DOB, IS_ACTIVE,
    AGE, DAYS_SINCE_LAST_FLIGHT, STALE_MEMBER, AS_OF_DATE,
    SOURCE_SYSTEM, SOURCE_FILE, SOURCE_ROW_NUMBER, FILE_BUSINESS_DATE, BATCH_ID
)
SELECT
    t.MEMBER_KEY,
    t.MEMBER_NAME,
    t.MEMBER_ID,
    t.ENROLLMENT_DATE,
    t.LAST_FLIGHT_DATE,
    t.TIER_CODE,
    t.AGENT_NAME,
    t.STATE,
    t.COUNTRY_RAW,
    t.COUNTRY_CODE,
    IFF(RLIKE(t.POST_CODE, '[0-9]+'), t.POST_CODE, NULL),
    t.DOB,
    t.IS_ACTIVE,
    CASE WHEN t.DOB IS NOT NULL THEN
        YEAR(TO_DATE($AS_OF_DATE)) - YEAR(t.DOB)
        - IFF(MONTH(TO_DATE($AS_OF_DATE)) * 100 + DAY(TO_DATE($AS_OF_DATE)) < MONTH(t.DOB) * 100 + DAY(t.DOB), 1, 0)
    END                                                                   AS AGE,
    DATEDIFF('day', t.LAST_FLIGHT_DATE, TO_DATE($AS_OF_DATE))             AS DAYS_SINCE_LAST_FLIGHT,
    COALESCE(DATEDIFF('day', t.LAST_FLIGHT_DATE, TO_DATE($AS_OF_DATE)) > 90, TRUE) AS STALE_MEMBER,
    TO_DATE($AS_OF_DATE),
    'SKYPOINTS_PROFILE',
    t.SOURCE_FILE,
    t.SOURCE_ROW_NUMBER,
    t.FILE_BUSINESS_DATE,
    t.BATCH_ID
FROM STAGING.TMP_MEMBER_BATCH t
WHERE NOT EXISTS (
    SELECT 1
    FROM DQ.DQ_RESULTS r
    WHERE r.BATCH_ID          = t.BATCH_ID
      AND r.FEED_TYPE         = 'MEMBER_PROFILE'
      AND r.SEVERITY          = 'ERROR'
      AND r.SOURCE_FILE       = t.SOURCE_FILE
      AND (r.SOURCE_ROW_NUMBER = t.SOURCE_ROW_NUMBER
           OR r.RULE_NAME = 'TRAILER_COUNT_MISMATCH')      -- a broken trailer rejects the whole file
);

-- Rows of a file with a broken trailer were not staged: record them as rejects too
INSERT INTO DQ.MEMBER_PROFILE_REJECTS (BATCH_ID, SOURCE_FILE, SOURCE_ROW_NUMBER, RAW_LINE, ERROR_RULES)
SELECT t.BATCH_ID, t.SOURCE_FILE, t.SOURCE_ROW_NUMBER, t.RAW_LINE, 'TRAILER_COUNT_MISMATCH'
FROM STAGING.TMP_MEMBER_BATCH t
WHERE EXISTS (SELECT 1 FROM DQ.DQ_RESULTS r
              WHERE r.BATCH_ID = t.BATCH_ID AND r.SOURCE_FILE = t.SOURCE_FILE AND r.RULE_NAME = 'TRAILER_COUNT_MISMATCH')
  AND NOT EXISTS (SELECT 1 FROM DQ.MEMBER_PROFILE_REJECTS x
                  WHERE x.BATCH_ID = t.BATCH_ID AND x.SOURCE_FILE = t.SOURCE_FILE
                    AND x.SOURCE_ROW_NUMBER = t.SOURCE_ROW_NUMBER);

-- Reconciliation: every parsed row is either staged or rejected
SELECT
    (SELECT COUNT(*) FROM STAGING.TMP_MEMBER_BATCH)                                          AS ROWS_PARSED,
    (SELECT COUNT(*) FROM STAGING.MEMBER_PROFILE_STG WHERE BATCH_ID = $BATCH_ID)              AS ROWS_STAGED,
    (SELECT COUNT(DISTINCT SOURCE_FILE, SOURCE_ROW_NUMBER)
       FROM DQ.MEMBER_PROFILE_REJECTS WHERE BATCH_ID = $BATCH_ID)                             AS ROWS_REJECTED,
    ROWS_PARSED = ROWS_STAGED + ROWS_REJECTED                                                 AS RECONCILED;
