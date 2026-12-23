-- =============================================================================
-- 08. Latest record wins + split members into the country tables
-- =============================================================================
-- Rule: one current row per member key (spec key column = Member Name).
-- The latest record is chosen by
--     1. LAST_FLIGHT_DATE    (most recent activity = where the member is now)
--     2. FILE_BUSINESS_DATE  (newer extract)
--     3. ENROLLMENT_DATE
--     4. incoming batch over what is already in CORE, then file / row order
-- If the winner's country differs from the country the member is currently
-- in, the member is deleted from the old country table and merged into the
-- new one, so a member is never in two country tables.
--
-- Only members touched by the batch are processed (incremental, not a full
-- rebuild), which is what keeps this workable at billions of rows per day.
-- Country tables come from CORE.COUNTRY_ROUTING, so a new country needs no
-- code change.
-- =============================================================================
USE DATABASE SKYPOINTS;

CREATE OR REPLACE PROCEDURE CORE.SP_APPLY_MEMBER_BATCH(P_BATCH_ID VARCHAR)
RETURNS VARCHAR
LANGUAGE SQL
EXECUTE AS CALLER
AS
$$
DECLARE
    v_cols      VARCHAR DEFAULT 'MEMBER_KEY, MEMBER_NAME, MEMBER_ID, ENROLLMENT_DATE, LAST_FLIGHT_DATE, TIER_CODE, '
                     || 'AGENT_NAME, STATE, COUNTRY_RAW, COUNTRY_CODE, POST_CODE, DOB, IS_ACTIVE, AGE, '
                     || 'DAYS_SINCE_LAST_FLIGHT, STALE_MEMBER, AS_OF_DATE, SOURCE_SYSTEM, SOURCE_FILE, '
                     || 'SOURCE_ROW_NUMBER, FILE_BUSINESS_DATE, BATCH_ID';
    v_merge_actions VARCHAR DEFAULT
           ' WHEN MATCHED THEN UPDATE SET'
        || ' t.MEMBER_NAME = s.MEMBER_NAME, t.MEMBER_ID = s.MEMBER_ID, t.ENROLLMENT_DATE = s.ENROLLMENT_DATE,'
        || ' t.LAST_FLIGHT_DATE = s.LAST_FLIGHT_DATE, t.TIER_CODE = s.TIER_CODE, t.AGENT_NAME = s.AGENT_NAME,'
        || ' t.STATE = s.STATE, t.COUNTRY_RAW = s.COUNTRY_RAW, t.COUNTRY_CODE = s.COUNTRY_CODE,'
        || ' t.POST_CODE = s.POST_CODE, t.DOB = s.DOB, t.IS_ACTIVE = s.IS_ACTIVE, t.AGE = s.AGE,'
        || ' t.DAYS_SINCE_LAST_FLIGHT = s.DAYS_SINCE_LAST_FLIGHT, t.STALE_MEMBER = s.STALE_MEMBER,'
        || ' t.AS_OF_DATE = s.AS_OF_DATE, t.SOURCE_SYSTEM = s.SOURCE_SYSTEM, t.SOURCE_FILE = s.SOURCE_FILE,'
        || ' t.SOURCE_ROW_NUMBER = s.SOURCE_ROW_NUMBER, t.FILE_BUSINESS_DATE = s.FILE_BUSINESS_DATE,'
        || ' t.BATCH_ID = s.BATCH_ID, t.UPDATED_TS = CURRENT_TIMESTAMP()'
        || ' WHEN NOT MATCHED THEN INSERT (MEMBER_KEY, MEMBER_NAME, MEMBER_ID, ENROLLMENT_DATE, LAST_FLIGHT_DATE,'
        || ' TIER_CODE, AGENT_NAME, STATE, COUNTRY_RAW, COUNTRY_CODE, POST_CODE, DOB, IS_ACTIVE, AGE,'
        || ' DAYS_SINCE_LAST_FLIGHT, STALE_MEMBER, AS_OF_DATE, SOURCE_SYSTEM, SOURCE_FILE, SOURCE_ROW_NUMBER,'
        || ' FILE_BUSINESS_DATE, BATCH_ID)'
        || ' VALUES (s.MEMBER_KEY, s.MEMBER_NAME, s.MEMBER_ID, s.ENROLLMENT_DATE, s.LAST_FLIGHT_DATE,'
        || ' s.TIER_CODE, s.AGENT_NAME, s.STATE, s.COUNTRY_RAW, s.COUNTRY_CODE, s.POST_CODE, s.DOB, s.IS_ACTIVE,'
        || ' s.AGE, s.DAYS_SINCE_LAST_FLIGHT, s.STALE_MEMBER, s.AS_OF_DATE, s.SOURCE_SYSTEM, s.SOURCE_FILE,'
        || ' s.SOURCE_ROW_NUMBER, s.FILE_BUSINESS_DATE, s.BATCH_ID)';
    v_sql       VARCHAR;
    v_changed   INTEGER DEFAULT 0;
    v_moved     INTEGER DEFAULT 0;
    c_tables CURSOR FOR
        SELECT COUNTRY_CODE, MIN(TARGET_TABLE) AS TARGET_TABLE
        FROM CORE.COUNTRY_ROUTING
        WHERE IS_ACTIVE
        GROUP BY COUNTRY_CODE;
BEGIN
    -- 1. Winner per member key among (this batch) + (current row in CORE)
    v_sql := 'CREATE OR REPLACE TEMPORARY TABLE CORE.TMP_MEMBER_WINNERS AS '
          || 'SELECT * FROM ('
          || '  SELECT ' || v_cols || ', 1 AS IS_INCOMING'
          || '  FROM STAGING.MEMBER_PROFILE_STG WHERE BATCH_ID = ?'
          || '  UNION ALL'
          || '  SELECT ' || v_cols || ', 0 AS IS_INCOMING'
          || '  FROM CORE.MEMBER_CURRENT'
          || '  WHERE MEMBER_KEY IN (SELECT MEMBER_KEY FROM STAGING.MEMBER_PROFILE_STG WHERE BATCH_ID = ?)'
          || ') '
          || 'QUALIFY ROW_NUMBER() OVER (PARTITION BY MEMBER_KEY ORDER BY '
          || '  LAST_FLIGHT_DATE DESC NULLS LAST, FILE_BUSINESS_DATE DESC NULLS LAST, ENROLLMENT_DATE DESC, '
          || '  IS_INCOMING DESC, SOURCE_FILE DESC, SOURCE_ROW_NUMBER DESC) = 1';
    EXECUTE IMMEDIATE :v_sql USING (P_BATCH_ID, P_BATCH_ID);

    -- Keep only members whose current row actually changes
    DELETE FROM CORE.TMP_MEMBER_WINNERS WHERE IS_INCOMING = 0;

    SELECT COUNT(*) INTO :v_changed FROM CORE.TMP_MEMBER_WINNERS;
    SELECT COUNT(*) INTO :v_moved
    FROM CORE.TMP_MEMBER_WINNERS w
    JOIN CORE.MEMBER_CURRENT c ON c.MEMBER_KEY = w.MEMBER_KEY
    WHERE c.COUNTRY_CODE <> w.COUNTRY_CODE;

    BEGIN TRANSACTION;

    -- 2. For every country table: remove members who now belong elsewhere,
    --    then upsert the members who belong here.
    FOR rec IN c_tables DO
        v_sql := 'DELETE FROM CORE.' || rec.TARGET_TABLE || ' t USING CORE.TMP_MEMBER_WINNERS w '
              || 'WHERE t.MEMBER_KEY = w.MEMBER_KEY AND w.COUNTRY_CODE <> ''' || rec.COUNTRY_CODE || '''';
        EXECUTE IMMEDIATE :v_sql;

        v_sql := 'MERGE INTO CORE.' || rec.TARGET_TABLE || ' t USING ('
              || 'SELECT * FROM CORE.TMP_MEMBER_WINNERS WHERE COUNTRY_CODE = ''' || rec.COUNTRY_CODE || ''''
              || ') s ON t.MEMBER_KEY = s.MEMBER_KEY' || v_merge_actions;
        EXECUTE IMMEDIATE :v_sql;
    END FOR;

    -- 3. Global current-member table
    v_sql := 'MERGE INTO CORE.MEMBER_CURRENT t USING CORE.TMP_MEMBER_WINNERS s '
          || 'ON t.MEMBER_KEY = s.MEMBER_KEY' || v_merge_actions;
    EXECUTE IMMEDIATE :v_sql;

    UPDATE RAW.FILE_AUDIT
       SET STATUS = 'PROCESSED', BATCH_ID = :P_BATCH_ID
     WHERE FEED_TYPE = 'MEMBER_PROFILE'
       AND STATUS = 'LANDED'
       AND SOURCE_FILE IN (SELECT DISTINCT SOURCE_FILE FROM STAGING.MEMBER_PROFILE_PARSED WHERE BATCH_ID = :P_BATCH_ID);

    COMMIT;
    RETURN 'Batch ' || P_BATCH_ID || ': ' || v_changed || ' members upserted, ' || v_moved || ' moved country';
EXCEPTION
    WHEN OTHER THEN
        ROLLBACK;
        RAISE;
END;
$$;

-- Run for the batch parsed in 05 (same session)
CALL CORE.SP_APPLY_MEMBER_BATCH($BATCH_ID);

-- -----------------------------------------------------------------------------
-- The same logic written out statically for one country (India), for review:
-- -----------------------------------------------------------------------------
-- DELETE FROM CORE.TABLE_INDIA t
-- USING CORE.TMP_MEMBER_WINNERS w
-- WHERE t.MEMBER_KEY = w.MEMBER_KEY AND w.COUNTRY_CODE <> 'IND';          -- moved out of India
--
-- MERGE INTO CORE.TABLE_INDIA t
-- USING (SELECT * FROM CORE.TMP_MEMBER_WINNERS WHERE COUNTRY_CODE = 'IND') s
--    ON t.MEMBER_KEY = s.MEMBER_KEY
-- WHEN MATCHED THEN UPDATE SET t.LAST_FLIGHT_DATE = s.LAST_FLIGHT_DATE, ...
-- WHEN NOT MATCHED THEN INSERT (...) VALUES (...);

-- -----------------------------------------------------------------------------
-- Post-load checks
-- -----------------------------------------------------------------------------
-- A member must be in exactly one country table (expect 0 rows)
SELECT MEMBER_KEY, COUNT(*) AS TABLES
FROM (
    SELECT MEMBER_KEY FROM CORE.TABLE_USA         UNION ALL
    SELECT MEMBER_KEY FROM CORE.TABLE_INDIA       UNION ALL
    SELECT MEMBER_KEY FROM CORE.TABLE_PHILIPPINES UNION ALL
    SELECT MEMBER_KEY FROM CORE.TABLE_CANADA      UNION ALL
    SELECT MEMBER_KEY FROM CORE.TABLE_AUSTRALIA
)
GROUP BY MEMBER_KEY
HAVING COUNT(*) > 1;

-- Country tables together must equal MEMBER_CURRENT (expect 0 rows)
SELECT 'MISSING_FROM_COUNTRY_TABLE' AS ISSUE, c.MEMBER_KEY, c.COUNTRY_CODE
FROM CORE.MEMBER_CURRENT c
WHERE NOT EXISTS (
    SELECT 1 FROM (
        SELECT MEMBER_KEY, COUNTRY_CODE FROM CORE.TABLE_USA         UNION ALL
        SELECT MEMBER_KEY, COUNTRY_CODE FROM CORE.TABLE_INDIA       UNION ALL
        SELECT MEMBER_KEY, COUNTRY_CODE FROM CORE.TABLE_PHILIPPINES UNION ALL
        SELECT MEMBER_KEY, COUNTRY_CODE FROM CORE.TABLE_CANADA      UNION ALL
        SELECT MEMBER_KEY, COUNTRY_CODE FROM CORE.TABLE_AUSTRALIA
    ) x
    WHERE x.MEMBER_KEY = c.MEMBER_KEY AND x.COUNTRY_CODE = c.COUNTRY_CODE
);
