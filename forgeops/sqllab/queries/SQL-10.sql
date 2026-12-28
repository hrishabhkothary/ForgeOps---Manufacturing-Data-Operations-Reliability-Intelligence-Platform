-- SQL-10  Pass/fail rate by test station
-- Concepts: conditional aggregation with FILTER and CASE, HAVING threshold
SELECT f.facility_code,
       pe.station_code,
       pe.event_type                                                          AS test_stage,
       count(*)                                                               AS tests,
       count(*) FILTER (WHERE pe.result = 'PASS')                             AS passed,
       sum(CASE WHEN pe.result = 'FAIL' THEN 1 ELSE 0 END)                    AS failed,
       round(100.0 * avg(CASE WHEN pe.result = 'PASS' THEN 1 ELSE 0 END), 2)  AS pass_rate_pct
  FROM production_events pe
  JOIN production_lines l ON l.id = pe.production_line_id
  JOIN facilities f       ON f.id = l.facility_id
 WHERE pe.event_type IN ('FUNCTIONAL_TEST', 'FINAL_QA')
   AND pe.event_timestamp >= :start_date
   AND pe.event_timestamp <  :end_date + 1
 GROUP BY f.facility_code, pe.station_code, pe.event_type
HAVING count(*) >= :min_tests
 ORDER BY pass_rate_pct ASC, tests DESC
