-- SQL-02  Batches planned for a day with no production events received
-- Concepts: LEFT JOIN anti-join, GROUP BY ... HAVING count(...) = 0
SELECT f.facility_code,
       p.partner_code,
       l.line_code,
       b.batch_number,
       b.status            AS batch_status,
       b.planned_quantity,
       count(pe.id)        AS events_received
  FROM production_batches b
  JOIN production_lines l       ON l.id = b.production_line_id
  JOIN facilities f             ON f.id = l.facility_id
  JOIN manufacturing_partners p ON p.id = f.partner_id
  LEFT JOIN production_events pe ON pe.batch_id = b.id
 WHERE b.production_date = :production_date
 GROUP BY f.facility_code, p.partner_code, l.line_code, b.batch_number, b.status, b.planned_quantity
HAVING count(pe.id) = 0
 ORDER BY f.facility_code, l.line_code
