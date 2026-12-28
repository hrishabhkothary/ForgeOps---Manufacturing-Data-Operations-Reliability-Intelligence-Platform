# 07 — SQL Investigation Handbook

The SQL Investigation Lab holds **27 executable investigations**. This handbook explains how to use them, which to
combine for each kind of problem, and walks through the most important ones in depth. The complete catalogue —
every query's business question, concepts, parameters, expected columns, interpretation and full SQL — is generated
from the code: [reference/sql_catalog_reference.md](reference/sql_catalog_reference.md).

## 1. How the queries run (and why they are safe)

- Every query executes on the **read-only** role inside a read-only transaction with a statement timeout; rows are
  capped; every run is logged (`SQLR-NNNNNN`) and audited.
- Parameters are **bound**, never concatenated. Types are checked (date, integer, number, text, choice) and date
  ranges are limited to 120 days.
- Defaults are relative to the **data reference date** — the last complete production day of the dataset (the day
  before the seed's anchor date). That makes the demo meaningful whenever you run it.
- Production days are **local facility days**: queries convert with `event_timestamp AT TIME ZONE f.timezone`.
- Run them from the UI (*SQL Investigation Lab*), the API (`POST /api/v1/sqllab/queries/{id}/execute`), or let
  ResolveIQ run them (only queries flagged *AI-approved*, 50-row limit).

## 2. The catalogue at a glance

| ID | Investigation | Main concepts |
|---|---|---|
| SQL-01 | Completed and scrapped units by partner and facility | Multi-table JOIN, `FILTER`, `NULLIF` |
| SQL-02 | Batches planned for a day with no production events | LEFT JOIN anti-join, `HAVING count = 0` |
| SQL-03 | Full traceability record for a serial number | 7-table JOIN, optional LEFT JOINs |
| SQL-04 | Downstream impact of a suspect component lot | `WITH RECURSIVE`, arrays, depth guard |
| SQL-05 | Daily output with 7-day moving average | `AT TIME ZONE`, window `AVG … ROWS`, `LAG` |
| SQL-06 | Latest stage of every device in a batch | `ROW_NUMBER()` top-1 per group |
| SQL-07 | Rank production lines by first-pass yield | `RANK`, `DENSE_RANK`, `PARTITION BY` |
| SQL-08 | Stage-to-stage cycle times on a line | `LAG`/`LEAD`, named `WINDOW`, `percentile_cont` |
| SQL-09 | Production events recorded out of sequence | `LAG` over time vs business order |
| SQL-10 | Pass/fail rate by test station | Conditional aggregation, `HAVING` |
| SQL-11 | Hour-by-hour event profile of a line (gap detection) | `generate_series` calendar, LEFT JOIN |
| SQL-12 | Data-arrival latency by partner and hour | `date_trunc`, interval maths, p50/p95 |
| SQL-13 | Serial numbers claimed by more than one batch | `UNION ALL`, JSONB `->>`, `string_agg` |
| SQL-14 | Overlapping serial-number allocations | Self-join, `int8range`, `&&`/`*`, `LATERAL` |
| SQL-15 | Duplicate production events | `ROW_NUMBER`, `COUNT() OVER` |
| SQL-16 | Partner-reported vs ForgeOps-recorded completions | Aggregating CTEs, `FULL OUTER JOIN` |
| SQL-17 | Production vs shipment per batch | CTEs, conditional `COUNT`, `CASE` |
| SQL-18 | Expected vs received production events per batch | Multi-level CTEs, `bool_or`, `GREATEST` |
| SQL-19 | API error-rate burst detection | `date_bin`, rolling window `SUM` |
| SQL-20 | Quarantined payload fields vs active schema | JSONB key functions, `LATERAL`, `FULL OUTER JOIN` |
| SQL-21 | SLA compliance, first response and MTTR by severity | Timestamp arithmetic, `FILTER`, `make_interval` |
| SQL-22 | Recurring incidents | `COUNT() OVER`, `LAG` on timestamps |
| SQL-23 | Daily output anomalies per line (z-score) | Window `AVG`/`STDDEV_SAMP`, trailing frame |
| SQL-24 | Optimisation demo — before (non-sargable filter) | `EXPLAIN ANALYZE` |
| SQL-25 | Optimisation demo — after (sargable range) | Composite index, half-open range |
| SQL-26 | Index usage statistics | `pg_stat_user_indexes`, catalog functions |
| SQL-27 | Devices with firmware not approved for release | `NOT EXISTS` anti-join, `array_agg` |

## 3. Investigation playbooks

| Problem | Query chain | What each step tells you |
|---|---|---|
| "Our production is missing" (S3) | SQL-02 → SQL-16 → SQL-18 → SQL-20 | Which batches are empty → how many units the partner reported → how many events are missing → which payload fields changed |
| Units stuck "in production" (S2) | SQL-18 → SQL-06 → SQL-11 | Which batch lacks events → which stage each device reached → in which hours late-stage events stopped |
| Duplicate serials (S1) | SQL-13 → SQL-14 → SQL-03 | Which serials collide → which allocations overlap and who allocated the later block → the physical unit's history |
| Data arriving late (S4) | SQL-12 → SQL-18 | Delay by hour (p50/p95/max) → were events delayed or lost? |
| Partner API errors (S5) | SQL-19 → SQL-12 | Burst windows and status codes → impact on arrival latency |
| Shipment mismatch (S6) | SQL-17 → SQL-06 | Shipped vs completed vs scrapped per batch → the scrapped units |
| Events out of order (S7) | SQL-09 → SQL-08 | Which station records later stages first → negative cycle times |
| Recall / containment | SQL-04 → SQL-03 | All downstream lots and devices of a suspect lot → each device's trace |
| Quality / performance review | SQL-01, SQL-05, SQL-07, SQL-10, SQL-23 | Output, trend, yield ranking, station failure rates, anomalies |
| Support performance | SQL-21 → SQL-22 | SLA compliance and MTTR → recurring problems to eliminate |
| Query performance | SQL-24 vs SQL-25 → SQL-26 | Effect of a sargable predicate → whether indexes are used |

## 4. Deep dives

### SQL-02 — Batches planned for a day with no production events

**Business context.** The fastest way to confirm a "missing data" report: a batch that was planned and released
for a day but has *no* events in ForgeOps means the data never arrived (or was rejected) — not that production
did not happen.

**Implementation.** An *anti-join*: start from `production_batches` for the day, `LEFT JOIN production_events`, and
keep groups where `count(pe.id) = 0` (`count` of a column ignores the NULLs produced by unmatched rows).

```sql
SELECT f.facility_code, p.partner_code, l.line_code, b.batch_number, b.status AS batch_status,
       b.planned_quantity, count(pe.id) AS events_received
  FROM production_batches b
  JOIN production_lines l       ON l.id = b.production_line_id
  JOIN facilities f             ON f.id = l.facility_id
  JOIN manufacturing_partners p ON p.id = f.partner_id
  LEFT JOIN production_events pe ON pe.batch_id = b.id
 WHERE b.production_date = :production_date
 GROUP BY f.facility_code, p.partner_code, l.line_code, b.batch_number, b.status, b.planned_quantity
HAVING count(pe.id) = 0
```

**Expected result.** In the default demo, the FAC-04 batch of the S3 day (and nothing else for that day).
**Interpretation.** One facility empty while its sister facility is fine points at a partner-side or
facility-specific feed problem; all facilities empty points at the platform. Continue with SQL-16 and SQL-20.

### SQL-04 — Downstream impact of a suspect component lot

**Business context.** Containment and recall scoping: if a supplier lot is suspect, every lot built from it, and
every device containing any of them, is affected — and some may already be shipped.

**Implementation.** `WITH RECURSIVE` walks the lot genealogy graph (`component_lot_genealogy.input_lot_id →
output_lot_id`) from the suspect lot; an array accumulates the path (`a.path || child.lot_number`) and a depth guard
(`depth < 5`) prevents runaway recursion. The result joins installed components to devices and counts how many are
already shipped (`FILTER (WHERE d.status = 'SHIPPED')`).

**Interpretation.** `genealogy_depth 0` rows are devices with the lot itself; deeper rows are devices built with
sub-assemblies made from it. `devices_already_shipped > 0` turns containment into a field action.

### SQL-09 — Production events recorded out of sequence

**Business context.** A unit tested before it was assembled is either a clock problem (data) or a process escape
(quality). Distinguishing the two quickly matters.

**Implementation.** `LAG()` over each device's events ordered by **time** returns the previous event; comparing its
**business sequence** (`stage_sequence`) with the current event's exposes inversions. A named `WINDOW` keeps the
four `LAG` calls consistent.

```sql
lag(pe.stage_sequence) OVER w AS previous_sequence
...
WINDOW w AS (PARTITION BY pe.device_id ORDER BY pe.event_timestamp, pe.id)
...
WHERE previous_sequence > stage_sequence
```

**Interpretation.** If every inversion is recorded by the same station with a constant offset (S7: `FT03`, −2 h),
the station clock is wrong; random stations point at the process. See the event-sequence runbook.

### SQL-14 — Overlapping serial-number allocations

**Business context.** Duplicate serials (S1) are a symptom; the cause is usually two allocations that share a range.

**Implementation.** A self-join over `serial_allocations` of the same product (`a.id < b.id` avoids pairs twice),
then PostgreSQL **range types**: `int8range(start, end, '[]') * int8range(...)` is the *intersection* of two closed
ranges, computed once in a `CROSS JOIN LATERAL`; `NOT isempty(...)` keeps real overlaps; `upper - lower` is the size.

**Interpretation.** The later allocation (`later_allocation_at`, `later_allocation_by`) is normally the one to fix;
`serials_overlapping` bounds the number of units that may need relabelling.

### SQL-16 — Partner-reported vs ForgeOps-recorded completions

**Business context.** The partner's MES says *N* units were completed; ForgeOps sees *M*. Where exactly is the gap?

**Implementation.** Two aggregating CTEs at the same grain (facility, line, work order, **local** production day):
`partner_side` from `partner_production_reports`, `internal_side` from PACKAGING/PASS events converted to the
facility's local day. A **FULL OUTER JOIN** keeps rows that exist on only one side; `COALESCE` builds the key and
the gap; a `CASE` classifies MATCHED / MISMATCHED / MISSING_IN_FORGEOPS / MISSING_PARTNER_REPORT. The internal side
first filters a slightly wider UTC window (`start - 1` to `end + 2`) so the index can be used, then applies the
exact local-day filter.

**Interpretation.** `MISSING_IN_FORGEOPS` with a large gap = the feed failed (S3); small `MISMATCHED` gaps = lost
events (S2) or late events still arriving; `MISSING_PARTNER_REPORT` = the partner's summary did not arrive.

### SQL-20 — Quarantined payload fields vs the active schema

**Business context.** When a whole file is rejected, you need to know *exactly* which fields changed before asking
the partner or approving a new schema.

**Implementation.** JSONB functions: `jsonb_object_keys(payload)` lists the keys present in each quarantined record
(counted per key); `jsonb_array_elements(s.fields)` unpacks the active schema's field list; a FULL OUTER JOIN of
observed vs expected classifies each field as present, MISSING (required), missing (optional) or UNEXPECTED.

**Expected result (S3).** `serial`, `event_time`, `station` MISSING; `serial_number`, `event_timestamp`,
`station_id`, `tz_offset`, `operator_badge` UNEXPECTED — a rename plus a new date format and two new fields.

### SQL-24 vs SQL-25 — Why sargable predicates matter

Both count one line's events by type for one day and return the **same rows**. SQL-24 filters with
`date(pe.event_timestamp AT TIME ZONE 'UTC') = :production_date` — wrapping the indexed column in a function makes
the composite index `ix_production_events_line_ts (production_line_id, event_timestamp)` unusable for the time
range, so PostgreSQL reads all of the line's events and filters them. SQL-25 uses a **half-open range**
`event_timestamp >= :day AND event_timestamp < :day + 1` and resolves the line id first, so the index range scan
reads only that day.

Run both with **EXPLAIN ANALYZE** in the Lab. In one run on the default demo dataset during development, SQL-24
removed 2,408 rows by filter and touched 426 buffers, SQL-25 removed 0 rows and touched 56 buffers (execution
0.44 ms vs 0.17 ms). The absolute times are tiny at demo scale; the rows and buffers are what grow with data volume.
SQL-26 then shows how often each index is actually used.

## 5. SQL concepts covered

| Concept | Queries |
|---|---|
| Joins (inner, left, full outer, self, anti-join, lateral) | 01, 02, 03, 14, 16, 17, 20, 27 |
| CTEs and recursive CTEs | 04, 05, 16, 17, 18, 20 |
| Window functions (ranking, offset, moving aggregates, frames) | 05, 06, 07, 08, 09, 15, 19, 22, 23 |
| Conditional aggregation (`FILTER`, `CASE`) | 01, 04, 07, 10, 17, 19, 21 |
| Time handling (time zones, `date_trunc`, `date_bin`, intervals, `generate_series`) | 05, 08, 11, 12, 19, 21 |
| Statistics (`percentile_cont`, `stddev_samp`, z-score) | 08, 12, 23 |
| Range types | 14 |
| JSONB | 13, 20 |
| Performance (EXPLAIN, sargability, index statistics) | 24, 25, 26 |

## 6. Writing your own (ad-hoc) queries

The *Ad-hoc SQL* tab accepts one read-only statement (`SELECT`, `WITH`, `EXPLAIN`, `VALUES`, `TABLE`). Rejected:
data changes, DDL, transaction control, `SET`, row locking, file/network/sleep functions, multiple statements. Even
a valid SELECT cannot read password hashes, e-mail addresses or revoked tokens — the role has no grant. Words inside
string literals are ignored by the guard, so `WHERE note ILIKE '%delete%'` is fine. Avoid using reserved words of the
deny-list as bare aliases (for example `AS comment`); quote them (`AS "comment"`) instead.
