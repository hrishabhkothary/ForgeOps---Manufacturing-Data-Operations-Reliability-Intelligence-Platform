-- SQL-16  Partner-reported vs ForgeOps-recorded completed units (per line / work order / local day)
-- Concepts: two aggregating CTEs reconciled with FULL OUTER JOIN, COALESCE, CASE classification
WITH partner_side AS (
    SELECT r.facility_code, r.line_code, r.work_order_number, r.production_date,
           sum(r.reported_completed) AS partner_qty
      FROM partner_production_reports r
      JOIN manufacturing_partners p ON p.id = r.partner_id
     WHERE p.partner_code = :partner_code
       AND r.production_date BETWEEN :start_date AND :end_date
     GROUP BY 1, 2, 3, 4
), internal_side AS (
    SELECT f.facility_code, l.line_code, wo.work_order_number,
           (pe.event_timestamp AT TIME ZONE f.timezone)::date AS production_date,
           count(DISTINCT pe.device_id) AS internal_qty
      FROM production_events pe
      JOIN production_lines l       ON l.id = pe.production_line_id
      JOIN facilities f             ON f.id = l.facility_id
      JOIN manufacturing_partners p ON p.id = f.partner_id
      JOIN production_batches b     ON b.id = pe.batch_id
      JOIN work_orders wo           ON wo.id = b.work_order_id
     WHERE p.partner_code = :partner_code
       AND pe.event_type = 'PACKAGING' AND pe.result = 'PASS'
       AND pe.event_timestamp >= :start_date - 1 AND pe.event_timestamp < :end_date + 2
       AND (pe.event_timestamp AT TIME ZONE f.timezone)::date BETWEEN :start_date AND :end_date
     GROUP BY 1, 2, 3, 4
)
SELECT coalesce(ps.production_date, i.production_date)       AS production_date,
       coalesce(ps.facility_code, i.facility_code)           AS facility_code,
       coalesce(ps.line_code, i.line_code)                   AS line_code,
       coalesce(ps.work_order_number, i.work_order_number)   AS work_order_number,
       ps.partner_qty,
       i.internal_qty,
       coalesce(ps.partner_qty, 0) - coalesce(i.internal_qty, 0) AS gap,
       CASE WHEN ps.partner_qty IS NULL                       THEN 'MISSING_PARTNER_REPORT'
            WHEN i.internal_qty IS NULL                       THEN 'MISSING_IN_FORGEOPS'
            WHEN ps.partner_qty = i.internal_qty               THEN 'MATCHED'
            ELSE 'MISMATCHED' END                             AS outcome
  FROM partner_side ps
  FULL OUTER JOIN internal_side i
    ON i.facility_code = ps.facility_code AND i.line_code = ps.line_code
   AND i.work_order_number = ps.work_order_number AND i.production_date = ps.production_date
 ORDER BY (coalesce(ps.partner_qty, 0) - coalesce(i.internal_qty, 0)) DESC, production_date
