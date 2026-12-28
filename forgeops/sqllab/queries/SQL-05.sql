-- SQL-05  Daily completed units per facility with a 7-day moving average
-- Concepts: CTE, time-zone aware dates (AT TIME ZONE), window AVG with ROWS frame, LAG
WITH daily AS (
    SELECT (pe.event_timestamp AT TIME ZONE f.timezone)::date AS production_date,
           f.facility_code,
           count(*) AS completed_units
      FROM production_events pe
      JOIN production_lines l ON l.id = pe.production_line_id
      JOIN facilities f       ON f.id = l.facility_id
     WHERE pe.event_type = 'PACKAGING' AND pe.result = 'PASS'
       AND pe.event_timestamp >= :start_date
       AND pe.event_timestamp <  :end_date + 1
     GROUP BY 1, 2
)
SELECT production_date,
       facility_code,
       completed_units,
       round(avg(completed_units) OVER (PARTITION BY facility_code ORDER BY production_date
                                        ROWS BETWEEN 6 PRECEDING AND CURRENT ROW), 1) AS moving_avg_7d,
       completed_units - lag(completed_units) OVER (PARTITION BY facility_code ORDER BY production_date)
                                                                                     AS change_vs_previous_day
  FROM daily
 ORDER BY facility_code, production_date
