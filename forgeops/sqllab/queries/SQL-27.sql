-- SQL-27  Devices carrying firmware that is not approved for their product
-- Concepts: NOT EXISTS anti-join, LEFT JOIN for the label, COALESCE, aggregation with samples
SELECT f.facility_code,
       pm.sku,
       d.firmware_version,
       coalesce(fr.status, 'UNKNOWN')                    AS firmware_status,
       count(*)                                          AS devices,
       count(*) FILTER (WHERE d.status = 'SHIPPED')      AS devices_shipped,
       (array_agg(d.serial_number ORDER BY d.serial_number))[1:5] AS sample_serials
  FROM devices d
  JOIN product_models pm        ON pm.id = d.product_model_id
  JOIN production_batches b     ON b.id = d.batch_id
  JOIN production_lines l       ON l.id = b.production_line_id
  JOIN facilities f             ON f.id = l.facility_id
  LEFT JOIN firmware_releases fr ON fr.product_model_id = d.product_model_id AND fr.version = d.firmware_version
 WHERE d.firmware_version IS NOT NULL
   AND NOT EXISTS (SELECT 1
                     FROM firmware_releases ok
                    WHERE ok.product_model_id = d.product_model_id
                      AND ok.version = d.firmware_version
                      AND ok.status = 'APPROVED')
 GROUP BY f.facility_code, pm.sku, d.firmware_version, coalesce(fr.status, 'UNKNOWN')
 ORDER BY devices DESC
