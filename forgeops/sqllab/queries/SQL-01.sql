-- SQL-01  Completed and scrapped units by partner and facility
-- Concepts: multi-table INNER JOIN, GROUP BY, conditional aggregation (FILTER), NULLIF
SELECT p.partner_code,
       p.name                                                                   AS partner_name,
       f.facility_code,
       f.city,
       count(*) FILTER (WHERE pe.event_type = 'PACKAGING' AND pe.result = 'PASS') AS completed_units,
       count(*) FILTER (WHERE pe.event_type = 'SCRAP')                          AS scrapped_units,
       round(100.0 * count(*) FILTER (WHERE pe.event_type = 'SCRAP')
             / NULLIF(count(*), 0), 2)                                          AS scrap_rate_pct
  FROM production_events pe
  JOIN production_lines l        ON l.id = pe.production_line_id
  JOIN facilities f              ON f.id = l.facility_id
  JOIN manufacturing_partners p  ON p.id = f.partner_id
 WHERE pe.event_type IN ('PACKAGING', 'SCRAP')
   AND pe.event_timestamp >= :start_date
   AND pe.event_timestamp <  :end_date + 1
 GROUP BY p.partner_code, p.name, f.facility_code, f.city
 ORDER BY completed_units DESC
