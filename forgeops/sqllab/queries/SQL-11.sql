-- SQL-11  Hour-by-hour event profile of a line for one local production day (gap detection)
-- Concepts: generate_series() calendar, LEFT JOIN to fill empty hours, AT TIME ZONE, CASE
WITH line AS (
    SELECT l.id AS line_id, f.timezone
      FROM production_lines l JOIN facilities f ON f.id = l.facility_id
     WHERE l.line_code = :line_code
), hours AS (
    SELECT generate_series(0, 23) AS local_hour
), counts AS (
    SELECT extract(hour FROM pe.event_timestamp AT TIME ZONE line.timezone)::int AS local_hour,
           count(*) FILTER (WHERE pe.event_type IN ('KITTING', 'SMT_PLACEMENT', 'ASSEMBLY', 'FIRMWARE_FLASH'))
               AS early_stage_events,
           count(*) FILTER (WHERE pe.event_type IN ('FUNCTIONAL_TEST', 'FINAL_QA', 'PACKAGING'))
               AS late_stage_events
      FROM production_events pe
      JOIN line ON line.line_id = pe.production_line_id
     WHERE (pe.event_timestamp AT TIME ZONE line.timezone)::date = :production_date
     GROUP BY 1
)
SELECT h.local_hour,
       coalesce(c.early_stage_events, 0) AS early_stage_events,
       coalesce(c.late_stage_events, 0)  AS late_stage_events,
       CASE WHEN coalesce(c.early_stage_events, 0) = 0 AND coalesce(c.late_stage_events, 0) = 0 THEN ''
            WHEN coalesce(c.late_stage_events, 0) * 3 < coalesce(c.early_stage_events, 0)
                THEN 'GAP: test/QA/pack events missing'
            ELSE '' END                  AS observation
  FROM hours h
  LEFT JOIN counts c USING (local_hour)
 ORDER BY h.local_hour
