-- SQL-13  Serial numbers claimed by more than one batch (registry, partner manifests, rejected ingestion)
-- Concepts: UNION ALL of three sources, JSONB ->> extraction, GROUP BY ... HAVING, string_agg
WITH claims AS (
    SELECT m.serial_number, m.batch_number, p.partner_code, 'PARTNER_MANIFEST' AS source, m.reported_at AS claimed_at
      FROM partner_serial_manifests m
      JOIN manufacturing_partners p ON p.id = m.partner_id
    UNION ALL
    SELECT d.serial_number, b.batch_number, p.partner_code, 'FORGEOPS_REGISTRY', d.registered_at
      FROM devices d
      JOIN production_batches b     ON b.id = d.batch_id
      JOIN production_lines l       ON l.id = b.production_line_id
      JOIN facilities f             ON f.id = l.facility_id
      JOIN manufacturing_partners p ON p.id = f.partner_id
    UNION ALL
    SELECT ir.canonical ->> 'serial_number', ir.canonical ->> 'batch_number', p.partner_code, 'REJECTED_INGESTION',
           ir.received_at
      FROM ingestion_records ir
      JOIN manufacturing_partners p ON p.id = ir.partner_id
     WHERE ir.error_code = 'SERIAL_ALREADY_REGISTERED'
)
SELECT serial_number,
       count(DISTINCT batch_number)              AS batches,
       string_agg(DISTINCT batch_number, ', ')   AS claimed_by_batches,
       string_agg(DISTINCT partner_code, ', ')   AS partners,
       string_agg(DISTINCT source, ', ')         AS evidence_sources,
       min(claimed_at)                           AS first_claim,
       max(claimed_at)                           AS last_claim
  FROM claims
 WHERE serial_number LIKE :serial_prefix || '-%'
 GROUP BY serial_number
HAVING count(DISTINCT batch_number) > 1
 ORDER BY serial_number
