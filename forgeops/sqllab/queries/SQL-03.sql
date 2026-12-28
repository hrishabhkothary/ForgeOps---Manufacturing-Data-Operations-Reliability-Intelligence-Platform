-- SQL-03  Full traceability record for one serial number
-- Concepts: multi-table INNER JOINs plus LEFT JOINs for optional relationships
SELECT d.serial_number,
       pm.sku,
       pm.name               AS product,
       d.status              AS device_status,
       d.firmware_version,
       b.batch_number,
       wo.work_order_number,
       l.line_code,
       f.facility_code,
       p.partner_code,
       dc.component_type,
       cl.lot_number,
       cl.supplier_name,
       cl.status             AS lot_status,
       s.shipment_number,
       s.destination_code
  FROM devices d
  JOIN product_models pm          ON pm.id = d.product_model_id
  JOIN production_batches b       ON b.id = d.batch_id
  JOIN work_orders wo             ON wo.id = b.work_order_id
  JOIN production_lines l         ON l.id = b.production_line_id
  JOIN facilities f               ON f.id = l.facility_id
  JOIN manufacturing_partners p   ON p.id = f.partner_id
  LEFT JOIN device_components dc  ON dc.device_id = d.id
  LEFT JOIN component_lots cl     ON cl.id = dc.component_lot_id
  LEFT JOIN shipments s           ON s.id = d.shipment_id
 WHERE d.serial_number = :serial_number
 ORDER BY dc.component_type
