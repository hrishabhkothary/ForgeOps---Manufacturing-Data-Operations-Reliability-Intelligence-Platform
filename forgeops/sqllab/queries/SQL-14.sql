-- SQL-14  Overlapping serial-number allocations (root cause of duplicate serials)
-- Concepts: self-join, PostgreSQL range types (int8range, && overlap, * intersection), CROSS JOIN LATERAL
SELECT a.allocation_code                   AS allocation_a,
       pa.partner_code                     AS partner_a,
       a.status                            AS status_a,
       b.allocation_code                   AS allocation_b,
       pb.partner_code                     AS partner_b,
       b.status                            AS status_b,
       pm.sku,
       lower(r.overlap)                    AS overlap_from,
       upper(r.overlap) - 1                AS overlap_to,
       upper(r.overlap) - lower(r.overlap) AS serials_overlapping,
       b.allocated_at                      AS later_allocation_at,
       b.allocated_by                      AS later_allocation_by
  FROM serial_allocations a
  JOIN serial_allocations b       ON b.product_model_id = a.product_model_id AND a.id < b.id
  JOIN product_models pm          ON pm.id = a.product_model_id
  JOIN manufacturing_partners pa  ON pa.id = a.partner_id
  JOIN manufacturing_partners pb  ON pb.id = b.partner_id
 CROSS JOIN LATERAL (
       SELECT int8range(a.range_start, a.range_end, '[]') * int8range(b.range_start, b.range_end, '[]') AS overlap
 ) r
 WHERE a.status <> 'REVOKED' AND b.status <> 'REVOKED'
   AND NOT isempty(r.overlap)
 ORDER BY serials_overlapping DESC
