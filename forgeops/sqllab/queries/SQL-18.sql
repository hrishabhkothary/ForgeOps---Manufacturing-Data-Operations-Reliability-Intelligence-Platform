-- SQL-18  Expected vs received production events per batch
-- Concepts: multi-level CTE aggregation (device -> batch), bool_or, GREATEST, arithmetic on aggregates
WITH scope AS (
    SELECT b.id, b.batch_number, b.production_date, b.status, f.facility_code, l.line_code, wo.work_order_number,
           f.partner_id
      FROM production_batches b
      JOIN production_lines l ON l.id = b.production_line_id
      JOIN facilities f       ON f.id = l.facility_id
      JOIN work_orders wo     ON wo.id = b.work_order_id
     WHERE b.production_date BETWEEN :start_date AND :end_date
       AND (:facility_code = 'ALL' OR f.facility_code = :facility_code)
), per_device AS (
    SELECT pe.batch_id, pe.device_id,
           count(DISTINCT pe.event_type) FILTER (WHERE pe.event_type <> 'SCRAP') AS stages,
           bool_or(pe.event_type = 'SCRAP')                                      AS scrapped,
           count(*)                                                              AS raw_events
      FROM production_events pe
     WHERE pe.batch_id IN (SELECT id FROM scope)
     GROUP BY pe.batch_id, pe.device_id
), per_batch AS (
    SELECT batch_id,
           count(*)                                                 AS devices,
           sum(CASE WHEN scrapped THEN stages + 1 ELSE 7 END)       AS expected_from_devices,
           sum(stages + CASE WHEN scrapped THEN 1 ELSE 0 END)       AS received_events,
           sum(raw_events)                                          AS raw_events
      FROM per_device GROUP BY batch_id
), reported AS (
    SELECT partner_id, line_code, work_order_number, production_date, sum(reported_completed) AS reported_units
      FROM partner_production_reports GROUP BY 1, 2, 3, 4
)
SELECT s.batch_number,
       s.facility_code,
       s.production_date,
       s.status                                                             AS batch_status,
       coalesce(pb.devices, 0)                                              AS devices_seen,
       r.reported_units                                                     AS partner_reported_units,
       greatest(coalesce(pb.expected_from_devices, 0), coalesce(r.reported_units, 0) * 7) AS expected_events,
       coalesce(pb.received_events, 0)                                      AS received_events,
       greatest(coalesce(pb.expected_from_devices, 0), coalesce(r.reported_units, 0) * 7)
           - coalesce(pb.received_events, 0)                                AS missing_events,
       coalesce(pb.raw_events, 0) - coalesce(pb.received_events, 0)         AS duplicate_events
  FROM scope s
  LEFT JOIN per_batch pb ON pb.batch_id = s.id
  LEFT JOIN reported r   ON r.partner_id = s.partner_id AND r.line_code = s.line_code
                        AND r.work_order_number = s.work_order_number AND r.production_date = s.production_date
 WHERE coalesce(pb.devices, 0) > 0 OR r.reported_units > 0
 ORDER BY missing_events DESC, duplicate_events DESC, s.production_date
