-- SQL-04  Downstream impact of a suspect component lot (containment / recall)
-- Concepts: WITH RECURSIVE (lot genealogy graph), arrays, depth guard
WITH RECURSIVE affected_lots AS (
    SELECT cl.id, cl.lot_number, cl.component_type, 0 AS depth, ARRAY[cl.lot_number::text] AS path
      FROM component_lots cl
     WHERE cl.lot_number = :lot_number
    UNION ALL
    SELECT child.id, child.lot_number, child.component_type, a.depth + 1, a.path || child.lot_number::text
      FROM affected_lots a
      JOIN component_lot_genealogy g ON g.input_lot_id = a.id
      JOIN component_lots child      ON child.id = g.output_lot_id
     WHERE a.depth < 5
)
SELECT al.lot_number                                            AS installed_lot,
       al.component_type,
       al.depth                                                 AS genealogy_depth,
       array_to_string(al.path, ' -> ')                         AS genealogy_path,
       count(DISTINCT d.id)                                     AS devices,
       count(DISTINCT d.id) FILTER (WHERE d.status = 'SHIPPED') AS devices_already_shipped,
       min(d.serial_number)                                     AS first_serial,
       max(d.serial_number)                                     AS last_serial
  FROM affected_lots al
  JOIN device_components dc ON dc.component_lot_id = al.id
  JOIN devices d            ON d.id = dc.device_id
 GROUP BY al.lot_number, al.component_type, al.depth, al.path
 ORDER BY al.depth, al.lot_number
