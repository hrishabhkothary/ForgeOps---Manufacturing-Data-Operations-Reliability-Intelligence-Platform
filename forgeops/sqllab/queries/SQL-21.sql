-- SQL-21  SLA compliance, first-response time and MTTR by severity
-- Concepts: timestamp arithmetic (extract epoch), FILTER on aggregates, make_interval, NULLIF
SELECT t.severity,
       count(*)                                                         AS tickets,
       count(*) FILTER (WHERE t.resolved_at IS NOT NULL)                AS resolved,
       round((avg(extract(epoch FROM t.first_response_at - t.created_at) / 60)
              FILTER (WHERE t.first_response_at IS NOT NULL))::numeric, 1) AS avg_first_response_min,
       round((avg(extract(epoch FROM t.resolved_at - t.created_at) / 60 - t.sla_paused_minutes)
              FILTER (WHERE t.resolved_at IS NOT NULL))::numeric, 1)    AS mttr_min,
       round(100.0 * count(*) FILTER (WHERE t.first_response_at <= t.response_due_at)
             / NULLIF(count(*) FILTER (WHERE t.first_response_at IS NOT NULL), 0), 1) AS response_sla_met_pct,
       round(100.0 * count(*) FILTER (WHERE t.resolved_at
                                         <= t.resolution_due_at + make_interval(mins => t.sla_paused_minutes))
             / NULLIF(count(*) FILTER (WHERE t.resolved_at IS NOT NULL), 0), 1)       AS resolution_sla_met_pct
  FROM support_tickets t
 WHERE t.created_at >= :start_date
   AND t.created_at <  :end_date + 1
 GROUP BY t.severity
 ORDER BY t.severity
