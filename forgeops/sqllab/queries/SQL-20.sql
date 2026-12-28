-- SQL-20  Field-level comparison of quarantined payloads with the active partner schema
-- Concepts: JSONB (jsonb_object_keys, jsonb_array_elements, ->>), LATERAL, FULL OUTER JOIN, CASE
WITH rejected AS (
    SELECT dl.payload, dl.partner_id, dl.record_type
      FROM dead_letter_events dl
      JOIN ingestion_runs r ON r.id = dl.run_id
     WHERE r.run_uid = :run_uid
), observed AS (
    SELECT k AS field_name, count(*) AS records_with_field
      FROM rejected, LATERAL jsonb_object_keys(rejected.payload) AS k
     GROUP BY k
), expected AS (
    SELECT f ->> 'name'                AS field_name,
           (f ->> 'required')::boolean AS required,
           f ->> 'maps_to'             AS maps_to,
           f ->> 'type'                AS field_type,
           s.version                   AS schema_version
      FROM integration_schemas s
     CROSS JOIN LATERAL jsonb_array_elements(s.fields) AS f
     WHERE s.status = 'ACTIVE'
       AND s.partner_id  = (SELECT partner_id FROM rejected LIMIT 1)
       AND s.record_type = (SELECT record_type FROM rejected LIMIT 1)
)
SELECT coalesce(o.field_name, e.field_name) AS field_name,
       e.schema_version,
       e.field_type,
       e.maps_to                            AS expected_canonical_field,
       e.required,
       o.records_with_field,
       CASE WHEN e.field_name IS NULL                    THEN 'UNEXPECTED - new in partner payload'
            WHEN o.field_name IS NULL AND e.required     THEN 'MISSING - required by schema'
            WHEN o.field_name IS NULL                    THEN 'missing (optional)'
            ELSE 'present' END              AS assessment
  FROM observed o
  FULL OUTER JOIN expected e ON e.field_name = o.field_name
 ORDER BY assessment, field_name
