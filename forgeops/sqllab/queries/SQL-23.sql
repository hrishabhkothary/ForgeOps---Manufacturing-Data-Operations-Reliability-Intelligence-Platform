-- SQL-23  Daily output anomalies per line (z-score against a trailing 14-day baseline)
-- Concepts: window AVG and STDDEV_SAMP over a trailing ROWS frame excluding the current row, z-score
WITH daily AS (
    SELECT f.facility_code,
           l.line_code,
           (pe.event_timestamp AT TIME ZONE f.timezone)::date AS production_date,
           count(*)                                           AS completed_units
      FROM production_events pe
      JOIN production_lines l ON l.id = pe.production_line_id
      JOIN facilities f       ON f.id = l.facility_id
     WHERE pe.event_type = 'PACKAGING' AND pe.result = 'PASS'
       AND pe.event_timestamp >= :start_date
       AND pe.event_timestamp <  :end_date + 1
     GROUP BY 1, 2, 3
), stats AS (
    SELECT d.*,
           avg(completed_units)         OVER w AS baseline_avg,
           stddev_samp(completed_units) OVER w AS baseline_stddev,
           count(*)                     OVER w AS baseline_days
      FROM daily d
    WINDOW w AS (PARTITION BY line_code ORDER BY production_date ROWS BETWEEN 14 PRECEDING AND 1 PRECEDING)
)
SELECT facility_code,
       line_code,
       production_date,
       completed_units,
       round(baseline_avg, 1)                                              AS baseline_avg,
       round(baseline_stddev, 1)                                           AS baseline_stddev,
       round((completed_units - baseline_avg) / NULLIF(baseline_stddev, 0), 2) AS z_score,
       CASE WHEN abs((completed_units - baseline_avg) / NULLIF(baseline_stddev, 0)) >= :z_threshold
            THEN 'ANOMALY' ELSE '' END                                     AS flag
  FROM stats
 WHERE baseline_days >= 4
 ORDER BY abs((completed_units - baseline_avg) / NULLIF(baseline_stddev, 0)) DESC NULLS LAST
