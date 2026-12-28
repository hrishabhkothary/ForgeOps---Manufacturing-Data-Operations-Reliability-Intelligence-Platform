-- SQL-07  Rank production lines by first-pass yield at functional test
-- Concepts: RANK() and DENSE_RANK() (network-wide and within facility), conditional COUNT DISTINCT
WITH line_yield AS (
    SELECT f.facility_code,
           l.line_code,
           count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'FUNCTIONAL_TEST')                     AS tested,
           count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'FUNCTIONAL_TEST' AND pe.result = 'PASS') AS passed
      FROM production_events pe
      JOIN production_lines l ON l.id = pe.production_line_id
      JOIN facilities f       ON f.id = l.facility_id
     WHERE pe.event_timestamp >= :start_date
       AND pe.event_timestamp <  :end_date + 1
     GROUP BY f.facility_code, l.line_code
)
SELECT facility_code,
       line_code,
       tested,
       passed,
       round(100.0 * passed / NULLIF(tested, 0), 2) AS first_pass_yield_pct,
       rank()       OVER (ORDER BY passed::numeric / NULLIF(tested, 0) DESC)                  AS network_rank,
       dense_rank() OVER (PARTITION BY facility_code ORDER BY passed::numeric / NULLIF(tested, 0) DESC) AS rank_in_facility
  FROM line_yield
 WHERE tested >= :min_tested
 ORDER BY network_rank, facility_code
