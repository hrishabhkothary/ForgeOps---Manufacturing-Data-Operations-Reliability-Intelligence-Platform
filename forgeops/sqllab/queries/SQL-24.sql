-- SQL-24  Optimisation demo (BEFORE): non-sargable predicate on the event timestamp
-- Concepts: EXPLAIN ANALYZE; wrapping an indexed column in a function prevents an index range scan
SELECT pe.event_type, count(*) AS events
  FROM production_events pe
  JOIN production_lines l ON l.id = pe.production_line_id
 WHERE l.line_code = :line_code
   AND date(pe.event_timestamp AT TIME ZONE 'UTC') = :production_date
 GROUP BY pe.event_type
 ORDER BY events DESC
