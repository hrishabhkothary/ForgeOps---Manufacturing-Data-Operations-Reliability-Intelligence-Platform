-- SQL-06  Latest stage of every device in a batch (find stuck / incomplete units)
-- Concepts: ROW_NUMBER() OVER (PARTITION BY ... ORDER BY ...), top-1-per-group, CASE
WITH ranked AS (
    SELECT d.serial_number,
           d.status,
           pe.event_type,
           pe.result,
           pe.event_timestamp,
           pe.station_code,
           row_number() OVER (PARTITION BY pe.device_id ORDER BY pe.event_timestamp DESC, pe.id DESC) AS rn
      FROM production_events pe
      JOIN devices d            ON d.id = pe.device_id
      JOIN production_batches b ON b.id = pe.batch_id
     WHERE b.batch_number = :batch_number
)
SELECT serial_number,
       status            AS device_status,
       event_type        AS latest_stage,
       result,
       event_timestamp   AS latest_event_at,
       station_code,
       CASE WHEN status = 'IN_PRODUCTION' THEN 'INCOMPLETE - no PACKAGING/SCRAP event'
            WHEN status = 'FAILED'        THEN 'FAILED - awaiting disposition'
            ELSE 'OK' END AS assessment
  FROM ranked
 WHERE rn = 1
 ORDER BY (status = 'IN_PRODUCTION') DESC, serial_number
