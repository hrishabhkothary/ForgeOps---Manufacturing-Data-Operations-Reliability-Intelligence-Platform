-- SQL-17  Production vs shipment per shipped batch
-- Concepts: CTEs, LEFT JOIN, COALESCE, conditional COUNT, CASE over/under classification
WITH shipped AS (
    SELECT sl.batch_id,
           sum(sl.quantity_shipped)                  AS shipped_qty,
           string_agg(DISTINCT s.shipment_number, ', ') AS shipments
      FROM shipment_lines sl
      JOIN shipments s ON s.id = sl.shipment_id
     WHERE sl.batch_id IS NOT NULL
       AND s.dispatched_at >= :start_date
       AND s.dispatched_at <  :end_date + 1
     GROUP BY sl.batch_id
), produced AS (
    SELECT b.id, b.batch_number, f.facility_code, wo.work_order_number, b.planned_quantity, b.completed_quantity,
           b.scrap_quantity, count(d.id) FILTER (WHERE d.shipment_id IS NOT NULL) AS devices_linked_to_shipment
      FROM production_batches b
      JOIN production_lines l ON l.id = b.production_line_id
      JOIN facilities f       ON f.id = l.facility_id
      JOIN work_orders wo     ON wo.id = b.work_order_id
      LEFT JOIN devices d     ON d.batch_id = b.id
     GROUP BY b.id, b.batch_number, f.facility_code, wo.work_order_number, b.planned_quantity, b.completed_quantity,
              b.scrap_quantity
)
SELECT p.batch_number,
       p.facility_code,
       p.work_order_number,
       p.planned_quantity,
       p.completed_quantity,
       p.scrap_quantity,
       s.shipped_qty,
       s.shipments,
       p.devices_linked_to_shipment,
       s.shipped_qty - p.completed_quantity AS difference,
       CASE WHEN s.shipped_qty > p.completed_quantity THEN 'OVER-SHIPPED'
            WHEN s.shipped_qty < p.completed_quantity THEN 'UNDER-SHIPPED'
            ELSE 'BALANCED' END            AS assessment
  FROM produced p
  JOIN shipped s ON s.batch_id = p.id
 ORDER BY abs(s.shipped_qty - p.completed_quantity) DESC, p.batch_number
