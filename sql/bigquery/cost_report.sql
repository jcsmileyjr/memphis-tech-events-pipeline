-- cost_report.sql -- what the BigQuery project has billed recently, per identity (Ticket B1, cost controls).
-- Read-only. Run as the project owner (reading job history needs bigquery.jobs.listAll, which the loader
-- and dbt service accounts do not have). It reads only metadata, so it bills a few MiB.
--
--   PowerShell, from the project folder (the SQL goes on stdin because of the backticks):
--     Get-Content sql\bigquery\cost_report.sql -Raw | bq.cmd query --quiet --use_legacy_sql=false --maximum_bytes_billed=20971520
--
-- Change the 7 to look further back. Remember: BigQuery bills at least 10 MiB per distinct table a query
-- reads, so tiny queries still show 10 MiB each. The free tier is 1 TiB (1048576 MiB) of queries a month.
SELECT
  user_email,
  COUNT(*) AS jobs,
  ROUND(SUM(total_bytes_billed) / POW(1024, 2)) AS total_mib_billed,
  ROUND(MAX(total_bytes_billed) / POW(1024, 2)) AS biggest_job_mib,
  ROUND(SUM(total_bytes_billed) / POW(1024, 4) * 100, 3) AS pct_of_monthly_free_tier
FROM `region-us`.INFORMATION_SCHEMA.JOBS_BY_PROJECT
WHERE creation_time > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 7 DAY)
  AND job_type = 'QUERY'
GROUP BY user_email
ORDER BY total_mib_billed DESC;
