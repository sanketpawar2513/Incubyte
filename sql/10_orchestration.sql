-- =============================================================================
-- 10. Production orchestration (template)
-- =============================================================================
-- Fill in <...> placeholders for your cloud account. Flow:
--
--   source system --> cloud storage --> Snowpipe (auto-ingest) --> RAW
--        --> stream on RAW --> task (every 15 min, only if new data)
--        --> 05 parse --> 06 validate --> 07 stage --> 08 split
--        --> 09 redemptions
--
-- Scale notes (billions of rows / day):
--   * Files should arrive split into 100-250 MB compressed chunks so COPY and
--     Snowpipe load them in parallel.
--   * Every step after RAW works only on the new batch (streams + BATCH_ID),
--     never on full history; MERGE touches only the member keys in the batch.
--   * RAW/STAGING are clustered by file / business date, CORE by country, so
--     batch filters and per-country reads prune micro-partitions.
--   * The transform warehouse is separate from the BI warehouse and can be
--     sized up (or multi-cluster) for the daily peak, then auto-suspends.
-- =============================================================================
USE DATABASE SKYPOINTS;

-- External stage + auto-ingest pipes (S3 example)
-- CREATE STORAGE INTEGRATION SKYPOINTS_S3_INT
--     TYPE = EXTERNAL_STAGE STORAGE_PROVIDER = 'S3' ENABLED = TRUE
--     STORAGE_AWS_ROLE_ARN = '<role-arn>' STORAGE_ALLOWED_LOCATIONS = ('s3://<bucket>/skypoints/');
-- CREATE STAGE RAW.SKYPOINTS_EXT_LANDING
--     URL = 's3://<bucket>/skypoints/' STORAGE_INTEGRATION = SKYPOINTS_S3_INT;

CREATE PIPE IF NOT EXISTS RAW.PIPE_MEMBER_PROFILE
    AUTO_INGEST = TRUE
AS
COPY INTO RAW.MEMBER_PROFILE_RAW (RAW_LINE, SOURCE_FILE, SOURCE_ROW_NUMBER, FILE_LAST_MODIFIED)
FROM (
    SELECT $1, METADATA$FILENAME, METADATA$FILE_ROW_NUMBER, METADATA$FILE_LAST_MODIFIED
    FROM @RAW.SKYPOINTS_EXT_LANDING
)
PATTERN = '.*SKYPOINTS_MEMBERS_[0-9]{8}.*'
FILE_FORMAT = (FORMAT_NAME = 'RAW.FF_MEMBER_PROFILE_LINE')
ON_ERROR = 'CONTINUE';

CREATE PIPE IF NOT EXISTS RAW.PIPE_REDEMPTION_FEED
    AUTO_INGEST = TRUE
AS
COPY INTO RAW.REDEMPTION_FEED_RAW (PAYLOAD, SOURCE_FILE, SOURCE_ROW_NUMBER, FILE_LAST_MODIFIED)
FROM (
    SELECT $1, METADATA$FILENAME, METADATA$FILE_ROW_NUMBER, METADATA$FILE_LAST_MODIFIED
    FROM @RAW.SKYPOINTS_EXT_LANDING
)
PATTERN = '.*SKYPOINTS_REDEMPTIONS_[0-9]{8}.*'
FILE_FORMAT = (FORMAT_NAME = 'RAW.FF_REDEMPTION_JSON')
ON_ERROR = 'CONTINUE';

-- Streams tell the task that something new landed
CREATE STREAM IF NOT EXISTS RAW.STRM_MEMBER_PROFILE_RAW  ON TABLE RAW.MEMBER_PROFILE_RAW  APPEND_ONLY = TRUE;
CREATE STREAM IF NOT EXISTS RAW.STRM_REDEMPTION_FEED_RAW ON TABLE RAW.REDEMPTION_FEED_RAW APPEND_ONLY = TRUE;

-- The SQL files of this repository, synced to Snowflake through a Git
-- repository object or uploaded to a stage, run as one script per batch.
-- CREATE TASK CORE.TASK_DAILY_MEMBER_LOAD
--     WAREHOUSE = <transform_wh>
--     SCHEDULE = '15 MINUTE'
--     WHEN SYSTEM$STREAM_HAS_DATA('RAW.STRM_MEMBER_PROFILE_RAW')
--       OR SYSTEM$STREAM_HAS_DATA('RAW.STRM_REDEMPTION_FEED_RAW')
-- AS
--     EXECUTE IMMEDIATE FROM @<repo_or_stage>/sql/run_batch.sql;
--     -- run_batch.sql: register files (end of 04) + 05 + 06 + 07 + 08 + 09,
--     -- then consume the streams, e.g.
--     -- CREATE OR REPLACE TEMPORARY TABLE RAW.TMP_STREAM_ACK AS SELECT 1 AS X FROM RAW.STRM_MEMBER_PROFILE_RAW LIMIT 0;
-- ALTER TASK CORE.TASK_DAILY_MEMBER_LOAD RESUME;

-- Alerting: fail loudly when a batch has errors above a threshold
-- CREATE ALERT DQ.ALERT_MEMBER_REJECT_RATE
--     WAREHOUSE = <transform_wh> SCHEDULE = '60 MINUTE'
--     IF (EXISTS (SELECT 1 FROM DQ.V_BATCH_SUMMARY WHERE REJECT_PCT > 1))
--     THEN CALL SYSTEM$SEND_EMAIL('<integration>', '<team@company.com>', 'SkyPoints load', 'Reject rate above 1%');
