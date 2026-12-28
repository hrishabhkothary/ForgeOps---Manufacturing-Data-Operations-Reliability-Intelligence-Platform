-- SQL-25  Optimisation demo (AFTER): sargable range predicate uses ix_production_events_line_ts
-- Concepts: EXPLAIN ANALYZE, composite index (production_line_id, event_timestamp), half-open ranges
SELECT pe.event_type, count(*) AS events
  FROM production_events pe
 WHERE pe.production_line_id = (SELECT id FROM production_lines WHERE line_code = :line_code)
   AND pe.event_timestamp >= :production_date
   AND pe.event_timestamp <  :production_date + 1
 GROUP BY pe.event_type
 ORDER BY events DESC
