-- SQL-09  Production events recorded out of sequence
-- Concepts: LAG() over time order compared with the business stage order, interval maths
WITH ordered AS (
    SELECT b.batch_number,
           d.serial_number,
           pe.event_type,
           pe.stage_sequence,
           pe.station_code,
           pe.event_timestamp,
           lag(pe.event_type)      OVER w AS previous_event,
           lag(pe.stage_sequence)  OVER w AS previous_sequence,
           lag(pe.station_code)    OVER w AS previous_station,
           lag(pe.event_timestamp) OVER w AS previous_ts
      FROM production_events pe
      JOIN devices d            ON d.id = pe.device_id
      JOIN production_batches b ON b.id = pe.batch_id
      JOIN production_lines l   ON l.id = pe.production_line_id
      JOIN facilities f         ON f.id = l.facility_id
     WHERE pe.event_type <> 'SCRAP'
       AND f.facility_code = :facility_code
       AND pe.event_timestamp >= :start_date
       AND pe.event_timestamp <  :end_date + 1
    WINDOW w AS (PARTITION BY pe.device_id ORDER BY pe.event_timestamp, pe.id)
)
SELECT batch_number,
       serial_number,
       previous_event   AS later_stage_recorded_first,
       previous_station AS recorded_by_station,
       event_type       AS earlier_stage_recorded_after,
       previous_ts      AS later_stage_timestamp,
       event_timestamp  AS earlier_stage_timestamp
  FROM ordered
 WHERE previous_sequence > stage_sequence
 ORDER BY batch_number, serial_number
