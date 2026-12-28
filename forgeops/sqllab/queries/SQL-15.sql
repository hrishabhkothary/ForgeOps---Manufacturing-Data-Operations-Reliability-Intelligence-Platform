-- SQL-15  Duplicate production events (same device, stage and timestamp under different event ids)
-- Concepts: ROW_NUMBER() and COUNT() over the natural key, keeping every copy for review
WITH numbered AS (
    SELECT b.batch_number,
           d.serial_number,
           pe.event_type,
           pe.event_timestamp,
           pe.event_uid,
           pe.received_at,
           row_number() OVER (PARTITION BY pe.device_id, pe.event_type, pe.event_timestamp
                              ORDER BY pe.received_at, pe.id) AS copy_number,
           count(*)     OVER (PARTITION BY pe.device_id, pe.event_type, pe.event_timestamp) AS copies
      FROM production_events pe
      JOIN devices d            ON d.id = pe.device_id
      JOIN production_batches b ON b.id = pe.batch_id
     WHERE pe.received_at >= :start_date
       AND pe.received_at <  :end_date + 1
)
SELECT batch_number, serial_number, event_type, event_timestamp, event_uid, copy_number, copies, received_at
  FROM numbered
 WHERE copies > 1
 ORDER BY batch_number, serial_number, event_type, copy_number
