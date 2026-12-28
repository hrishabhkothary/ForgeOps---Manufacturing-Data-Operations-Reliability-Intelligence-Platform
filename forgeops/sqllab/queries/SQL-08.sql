-- SQL-08  Stage-to-stage cycle times on a production line
-- Concepts: LAG() and LEAD() over a per-device window, interval arithmetic, percentile_cont
WITH seq AS (
    SELECT pe.device_id,
           pe.event_type,
           pe.stage_sequence,
           pe.event_timestamp,
           lag(pe.event_type)       OVER w AS previous_stage,
           lag(pe.event_timestamp)  OVER w AS previous_ts,
           lead(pe.event_timestamp) OVER w AS next_ts
      FROM production_events pe
      JOIN production_lines l ON l.id = pe.production_line_id
     WHERE l.line_code = :line_code
       AND pe.event_type <> 'SCRAP'
       AND pe.event_timestamp >= :start_date
       AND pe.event_timestamp <  :end_date + 1
    WINDOW w AS (PARTITION BY pe.device_id ORDER BY pe.stage_sequence)
)
SELECT previous_stage || ' -> ' || event_type                                             AS transition,
       count(*)                                                                         AS devices,
       round(avg(extract(epoch FROM event_timestamp - previous_ts) / 60)::numeric, 1)   AS avg_minutes,
       round((percentile_cont(0.95) WITHIN GROUP (
              ORDER BY extract(epoch FROM event_timestamp - previous_ts) / 60))::numeric, 1) AS p95_minutes,
       count(*) FILTER (WHERE event_timestamp < previous_ts)                            AS negative_durations,
       count(*) FILTER (WHERE next_ts IS NULL AND event_type <> 'PACKAGING')            AS devices_stopped_here
  FROM seq
 WHERE previous_ts IS NOT NULL
 GROUP BY previous_stage, event_type
 ORDER BY min(stage_sequence)
