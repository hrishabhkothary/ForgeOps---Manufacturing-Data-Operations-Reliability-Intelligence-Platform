-- SQL-12  Data-arrival latency by partner, channel and event hour
-- Concepts: date_trunc, interval -> minutes, percentile_cont (median / p95), MAX
SELECT p.partner_code,
       pe.source_channel,
       date_trunc('hour', pe.event_timestamp)                                              AS event_hour,
       count(*)                                                                           AS events,
       round((percentile_cont(0.50) WITHIN GROUP (
              ORDER BY extract(epoch FROM pe.received_at - pe.event_timestamp) / 60))::numeric, 1) AS p50_delay_min,
       round((percentile_cont(0.95) WITHIN GROUP (
              ORDER BY extract(epoch FROM pe.received_at - pe.event_timestamp) / 60))::numeric, 1) AS p95_delay_min,
       round(max(extract(epoch FROM pe.received_at - pe.event_timestamp) / 60)::numeric, 1) AS max_delay_min
  FROM production_events pe
  JOIN production_lines l       ON l.id = pe.production_line_id
  JOIN facilities f             ON f.id = l.facility_id
  JOIN manufacturing_partners p ON p.id = f.partner_id
 WHERE p.partner_code = :partner_code
   AND pe.event_timestamp >= :start_date
   AND pe.event_timestamp <  :end_date + 1
 GROUP BY p.partner_code, pe.source_channel, date_trunc('hour', pe.event_timestamp)
 ORDER BY event_hour
