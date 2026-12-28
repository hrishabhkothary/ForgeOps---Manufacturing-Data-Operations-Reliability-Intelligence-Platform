-- SQL-19  API error-rate burst detection in 5-minute buckets
-- Concepts: date_bin() time bucketing, conditional aggregation, rolling window SUM over ROWS frame
WITH buckets AS (
    SELECT date_bin(interval '5 minutes', r.requested_at, timestamptz '2000-01-01') AS bucket_start,
           count(*)                                       AS requests,
           count(*) FILTER (WHERE r.outcome <> 'SUCCESS') AS failures,
           count(*) FILTER (WHERE r.attempt > 1)          AS retries,
           round(avg(r.latency_ms))                       AS avg_latency_ms,
           max(r.latency_ms)                              AS max_latency_ms
      FROM api_request_logs r
      JOIN partner_integrations i ON i.id = r.integration_id
     WHERE i.integration_code = :integration_code
       AND r.requested_at >= :start_date
       AND r.requested_at <  :end_date + 1
     GROUP BY 1
)
SELECT bucket_start,
       requests,
       failures,
       round(100.0 * failures / requests, 1)                                       AS failure_pct,
       retries,
       avg_latency_ms,
       max_latency_ms,
       round(100.0 * sum(failures) OVER w / NULLIF(sum(requests) OVER w, 0), 1)    AS rolling_30min_failure_pct,
       CASE WHEN 100.0 * failures / requests >= :burst_threshold_pct THEN 'BURST' ELSE '' END AS flag
  FROM buckets
WINDOW w AS (ORDER BY bucket_start ROWS BETWEEN 5 PRECEDING AND CURRENT ROW)
 ORDER BY bucket_start
