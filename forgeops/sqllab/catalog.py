"""Catalog of SQL investigations (metadata). SQL text lives in ``queries/<ID>.sql``."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, Literal

QUERY_DIR = Path(__file__).parent / "queries"
ParamType = Literal["date", "int", "float", "text"]


@dataclass(frozen=True)
class Param:
    name: str
    type: ParamType
    label: str
    # Default: a literal, an offset in days from the reference date ("ref-13"), or SQL tried in order.
    default: Any = None
    default_sql: tuple[str, ...] = ()
    choices_sql: str | None = None
    min: float | None = None
    max: float | None = None
    help: str = ""


@dataclass(frozen=True)
class CatalogQuery:
    id: str
    title: str
    category: str
    business_question: str
    concepts: tuple[str, ...]
    tables: tuple[str, ...]
    explanation: str
    expected_output: tuple[str, ...]
    interpretation: str
    relevance: str
    params: tuple[Param, ...] = ()
    scenarios: tuple[str, ...] = ()
    ai_approved: bool = True
    explain_demo: bool = False
    chart: dict[str, str] | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def sql(self) -> str:
        return load_sql(self.id)


@cache
def load_sql(query_id: str) -> str:
    text = (QUERY_DIR / f"{query_id}.sql").read_text(encoding="utf-8")
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--")).strip()


def raw_sql(query_id: str) -> str:
    return (QUERY_DIR / f"{query_id}.sql").read_text(encoding="utf-8").strip()


START = Param("start_date", "date", "From (date)", default="ref-13")
END = Param("end_date", "date", "To (date, inclusive)", default="ref")
PARTNERS = "SELECT partner_code FROM manufacturing_partners ORDER BY 1"
FACILITIES = "SELECT facility_code FROM facilities ORDER BY 1"
LINES = "SELECT line_code FROM production_lines ORDER BY 1"

CATALOG: tuple[CatalogQuery, ...] = (
    CatalogQuery(
        "SQL-01",
        "Completed and scrapped units by partner and facility",
        "Production analytics",
        "How many units did each partner facility complete and scrap in the period, and what is the scrap rate?",
        ("INNER JOIN (multi-table)", "GROUP BY", "Conditional aggregation (FILTER)", "NULLIF"),
        ("production_events", "production_lines", "facilities", "manufacturing_partners"),
        "Production events are joined up the hierarchy event -> line -> facility -> partner. FILTER clauses count "
        "PACKAGING passes (completed units) and SCRAP events in a single pass; NULLIF prevents division by zero.",
        (
            "partner_code",
            "partner_name",
            "facility_code",
            "city",
            "completed_units",
            "scrapped_units",
            "scrap_rate_pct",
        ),
        "A facility with a scrap rate well above its peers (e.g. 4% vs 2%) warrants a yield review with the partner.",
        "Gives operations the authoritative output per partner site - the basis for capacity, yield and partner "
        "performance discussions.",
        (START, END),
        chart={"type": "bar", "x": "facility_code", "y": "completed_units"},
    ),
    CatalogQuery(
        "SQL-02",
        "Batches planned for a day with no production events",
        "Missing data",
        "Which production batches were planned for a given day but have not delivered a single production event?",
        ("LEFT JOIN", "Anti-join with HAVING count = 0", "GROUP BY"),
        ("production_batches", "production_lines", "facilities", "manufacturing_partners", "production_events"),
        "Starting from planned batches, a LEFT JOIN keeps batches even when no event matches. Grouping and "
        "HAVING count(pe.id) = 0 leaves only batches with zero events - data that should exist but does not.",
        (
            "facility_code",
            "partner_code",
            "line_code",
            "batch_number",
            "batch_status",
            "planned_quantity",
            "events_received",
        ),
        "Both FAC-04 batches for yesterday with 0 events while the partner says they ran points to an ingestion "
        "problem (Scenario 3), not a production stop.",
        "The fastest way to confirm a 'missing data' report: separates 'the factory did not produce' from 'the data "
        "did not arrive'.",
        (Param("production_date", "date", "Production date", default="ref"),),
        scenarios=("S3",),
    ),
    CatalogQuery(
        "SQL-03",
        "Full traceability record for a serial number",
        "Traceability",
        "Where, when and from which component lots was a specific device built, and has it shipped?",
        ("INNER JOIN (7 tables)", "LEFT JOIN for optional data"),
        (
            "devices",
            "product_models",
            "production_batches",
            "work_orders",
            "production_lines",
            "facilities",
            "manufacturing_partners",
            "device_components",
            "component_lots",
            "shipments",
        ),
        "Mandatory relationships (batch, work order, line, facility, partner) use INNER JOINs; components and "
        "shipment are LEFT JOINs so a unit that has not shipped yet still appears.",
        (
            "serial_number",
            "sku",
            "product",
            "device_status",
            "firmware_version",
            "batch_number",
            "work_order_number",
            "line_code",
            "facility_code",
            "partner_code",
            "component_type",
            "lot_number",
            "supplier_name",
            "lot_status",
            "shipment_number",
            "destination_code",
        ),
        "One row per installed component. A lot_status of QUARANTINED on a shipped unit triggers a containment "
        "action for that serial.",
        "Serial-level traceability is what quality, customer service and recall teams ask for first.",
        (
            Param(
                "serial_number",
                "text",
                "Serial number",
                default_sql=(
                    "SELECT canonical ->> 'serial_number' FROM ingestion_records WHERE error_code = "
                    "'SERIAL_ALREADY_REGISTERED' ORDER BY id LIMIT 1",
                    "SELECT serial_number FROM devices ORDER BY id LIMIT 1",
                ),
            ),
        ),
        scenarios=("S1",),
    ),
    CatalogQuery(
        "SQL-04",
        "Downstream impact of a suspect component lot",
        "Traceability",
        "If a supplier lot is suspect, which sub-assembly lots and which finished devices contain it?",
        ("WITH RECURSIVE", "Graph traversal", "Arrays", "Depth guard"),
        ("component_lots", "component_lot_genealogy", "device_components", "devices"),
        "The anchor selects the suspect lot; the recursive member follows genealogy edges (input lot -> output "
        "lot) to every sub-assembly built from it. Devices are then joined to any lot in the tree.",
        (
            "installed_lot",
            "component_type",
            "genealogy_depth",
            "genealogy_path",
            "devices",
            "devices_already_shipped",
            "first_serial",
            "last_serial",
        ),
        "Depth 0 = devices with the lot fitted directly; depth 1 = devices whose mainboard was built from it. "
        "Shipped devices define the scope of a customer-facing containment.",
        "Containment speed matters: this answers a recall-scope question in one query instead of manual "
        "spreadsheet tracing.",
        (
            Param(
                "lot_number",
                "text",
                "Component lot",
                default_sql=(
                    "SELECT lot_number FROM component_lots WHERE status = 'QUARANTINED' ORDER BY id LIMIT 1",
                    "SELECT lot_number FROM component_lots WHERE component_type = 'SOC' ORDER BY id LIMIT 1",
                ),
            ),
        ),
    ),
    CatalogQuery(
        "SQL-05",
        "Daily output with 7-day moving average",
        "Production analytics",
        "How is daily completed output trending per facility, smoothing out day-to-day noise?",
        ("CTE", "AT TIME ZONE (local production day)", "Window AVG with ROWS frame", "LAG"),
        ("production_events", "production_lines", "facilities"),
        "A CTE aggregates completed units per facility per local day; AVG() OVER a 7-row frame gives the moving "
        "average and LAG() the change versus the previous day.",
        ("production_date", "facility_code", "completed_units", "moving_avg_7d", "change_vs_previous_day"),
        "A day far below the moving average (or missing entirely) is the first hint of a data or production gap.",
        "Trend lines drive staffing and capacity decisions; local-day bucketing avoids splitting shifts at UTC "
        "midnight.",
        (START, END),
        chart={"type": "line", "x": "production_date", "y": "completed_units", "color": "facility_code"},
    ),
    CatalogQuery(
        "SQL-06",
        "Latest stage of every device in a batch",
        "Missing data",
        "Which devices in a batch never reached packaging or scrap, and where did they stop?",
        ("ROW_NUMBER()", "Top-1 per group", "CASE"),
        ("production_events", "devices", "production_batches"),
        "ROW_NUMBER() ranks each device's events newest first; keeping rn = 1 gives the current stage per device.",
        ("serial_number", "device_status", "latest_stage", "result", "latest_event_at", "station_code", "assessment"),
        "Ten units whose latest stage is FIRMWARE_FLASH in a batch the partner reports complete means later-stage "
        "events were lost (Scenario 2).",
        "Shows exactly which serials are incomplete - the list a partner needs to replay data or re-test units.",
        (
            Param(
                "batch_number",
                "text",
                "Batch number",
                default_sql=(
                    "SELECT b.batch_number FROM production_batches b JOIN devices d ON d.batch_id = b.id "
                    "WHERE b.status = 'COMPLETED' AND d.status = 'IN_PRODUCTION' GROUP BY b.batch_number "
                    "ORDER BY count(*) DESC LIMIT 1",
                    "SELECT batch_number FROM production_batches ORDER BY id LIMIT 1",
                ),
            ),
        ),
        scenarios=("S2",),
    ),
    CatalogQuery(
        "SQL-07",
        "Rank production lines by first-pass yield",
        "Production analytics",
        "Which lines have the best and worst first-pass yield at functional test, overall and within each site?",
        ("RANK()", "DENSE_RANK()", "PARTITION BY", "COUNT DISTINCT with FILTER"),
        ("production_events", "production_lines", "facilities"),
        "First-pass yield = devices passing FUNCTIONAL_TEST / devices tested. RANK() ranks across the network "
        "(ties leave gaps); DENSE_RANK() ranks within each facility without gaps.",
        ("facility_code", "line_code", "tested", "passed", "first_pass_yield_pct", "network_rank", "rank_in_facility"),
        "The bottom-ranked line in a facility is where a process engineer should start.",
        "Yield ranking turns raw test data into a prioritised improvement list.",
        (START, END, Param("min_tested", "int", "Minimum devices tested", default=20, min=1, max=100000)),
        chart={"type": "bar", "x": "line_code", "y": "first_pass_yield_pct"},
    ),
    CatalogQuery(
        "SQL-08",
        "Stage-to-stage cycle times on a line",
        "Production analytics",
        "How long do devices spend between consecutive stages on a line, and where do they stop?",
        ("LAG()", "LEAD()", "Named WINDOW", "percentile_cont", "Interval arithmetic"),
        ("production_events", "production_lines"),
        "Per device, LAG() gives the previous stage timestamp (cycle time) and LEAD() the next one (NULL means "
        "the device stopped at this stage). Results are aggregated per transition.",
        ("transition", "devices", "avg_minutes", "p95_minutes", "negative_durations", "devices_stopped_here"),
        "Negative durations indicate clock or sequencing problems; a high p95 identifies the bottleneck stage.",
        "Cycle-time analysis finds bottlenecks and exposes data-integrity issues such as clock drift.",
        (Param("line_code", "text", "Production line", default="FAC08-L01", choices_sql=LINES), START, END),
        scenarios=("S7",),
    ),
    CatalogQuery(
        "SQL-09",
        "Production events recorded out of sequence",
        "Data integrity",
        "Which devices have a later production stage timestamped before an earlier one?",
        ("LAG()", "Ordering by time vs by business sequence", "Window partitions"),
        ("production_events", "devices", "production_batches", "production_lines", "facilities"),
        "Events are ordered by timestamp per device. When the previous event's stage number is higher than the "
        "current one, the later stage was recorded first - an impossible sequence.",
        (
            "batch_number",
            "serial_number",
            "later_stage_recorded_first",
            "recorded_by_station",
            "earlier_stage_recorded_after",
            "later_stage_timestamp",
            "earlier_stage_timestamp",
        ),
        "If every violation comes from one station with a constant offset, the station clock is wrong "
        "(Scenario 7) rather than the process.",
        "Out-of-order events break traceability and can hide skipped tests - both quality-critical.",
        (Param("facility_code", "text", "Facility", default="FAC-08", choices_sql=FACILITIES), START, END),
        scenarios=("S7",),
    ),
    CatalogQuery(
        "SQL-10",
        "Pass/fail rate by test station",
        "Production analytics",
        "Which test stations have the lowest pass rates?",
        ("Conditional aggregation (FILTER and CASE)", "HAVING", "AVG of a CASE expression"),
        ("production_events", "production_lines", "facilities"),
        "FILTER and CASE count passes and failures per station in one scan; AVG(CASE ...) yields the pass rate.",
        ("facility_code", "station_code", "test_stage", "tests", "passed", "failed", "pass_rate_pct"),
        "A station far below the others on the same line points to fixture or calibration issues.",
        "Station-level quality monitoring catches equipment problems before they affect yield targets.",
        (START, END, Param("min_tests", "int", "Minimum tests", default=10, min=1, max=100000)),
    ),
    CatalogQuery(
        "SQL-11",
        "Hour-by-hour event profile of a line (gap detection)",
        "Missing data",
        "During which hours of a production day did a line stop sending later-stage events?",
        ("generate_series()", "LEFT JOIN to a calendar", "AT TIME ZONE", "CASE"),
        ("production_events", "production_lines", "facilities"),
        "A 0-23 hour calendar is LEFT JOINed to hourly counts so empty hours appear explicitly. Early-stage and "
        "late-stage events are counted separately; hours where late stages vanish are flagged.",
        ("local_hour", "early_stage_events", "late_stage_events", "observation"),
        "Hours 9-12 with kitting/assembly but no test/QA/pack events match an edge-gateway outage (Scenario 2).",
        "Pinpoints the outage window so the partner knows exactly which period to replay.",
        (
            Param(
                "line_code",
                "text",
                "Production line",
                choices_sql=LINES,
                default_sql=(
                    "SELECT l.line_code FROM production_batches b JOIN production_lines l ON l.id = b.production_line_id "
                    "JOIN devices d ON d.batch_id = b.id WHERE b.status = 'COMPLETED' AND d.status = 'IN_PRODUCTION' "
                    "GROUP BY l.line_code ORDER BY count(*) DESC LIMIT 1",
                    "SELECT 'FAC03-L01'",
                ),
            ),
            Param(
                "production_date",
                "date",
                "Production date (local)",
                default_sql=(
                    "SELECT b.production_date FROM production_batches b JOIN devices d ON d.batch_id = b.id "
                    "WHERE b.status = 'COMPLETED' AND d.status = 'IN_PRODUCTION' GROUP BY b.production_date "
                    "ORDER BY count(*) DESC LIMIT 1",
                ),
                default="ref-3",
            ),
        ),
        scenarios=("S2",),
        chart={"type": "bar", "x": "local_hour", "y": "late_stage_events"},
    ),
    CatalogQuery(
        "SQL-12",
        "Data-arrival latency by partner and hour",
        "Integration",
        "How long after events happen on the factory floor do they reach ForgeOps?",
        ("date_trunc", "Interval to minutes", "percentile_cont (median, p95)", "MAX"),
        ("production_events", "production_lines", "facilities", "manufacturing_partners"),
        "received_at - event_timestamp is the arrival delay. Median and p95 per event hour separate normal "
        "jitter from systematic delays.",
        ("partner_code", "source_channel", "event_hour", "events", "p50_delay_min", "p95_delay_min", "max_delay_min"),
        "A block of hours with p95 delays of 6-9 hours, then normal values, matches a stalled connector that later "
        "drained its backlog (Scenario 4).",
        "Latency SLAs decide whether dashboards can be trusted in real time.",
        (Param("partner_code", "text", "Partner", default="SPA", choices_sql=PARTNERS), START, END),
        scenarios=("S4",),
        chart={"type": "line", "x": "event_hour", "y": "p95_delay_min"},
    ),
    CatalogQuery(
        "SQL-13",
        "Serial numbers claimed by more than one batch",
        "Data integrity",
        "Are any serial numbers claimed by two different batches across the registry, partner manifests and "
        "rejected ingestion records?",
        ("UNION ALL", "JSONB ->> extraction", "GROUP BY ... HAVING", "string_agg"),
        ("partner_serial_manifests", "devices", "production_batches", "ingestion_records", "manufacturing_partners"),
        "Every claim of a serial (registry, partner manifest, rejected ingestion) is stacked with UNION ALL; "
        "serials claimed by more than one batch are duplicates.",
        ("serial_number", "batches", "claimed_by_batches", "partners", "evidence_sources", "first_claim", "last_claim"),
        "Serials claimed by a Kestrel batch and a Nordhavn batch prove a cross-partner duplicate (Scenario 1).",
        "Duplicate serials break warranty, activation and recall processes; they must never be silently merged.",
        (Param("serial_prefix", "text", "Serial prefix", default="HB2"),),
        scenarios=("S1",),
    ),
    CatalogQuery(
        "SQL-14",
        "Overlapping serial-number allocations",
        "Data integrity",
        "Do any two serial allocations for the same product overlap?",
        ("Self-join", "Range types (int8range)", "&& / * range operators", "CROSS JOIN LATERAL"),
        ("serial_allocations", "product_models", "manufacturing_partners"),
        "Each allocation pair is compared once (a.id < b.id). int8range intersection gives the overlapping "
        "serials; isempty() filters non-overlapping pairs.",
        (
            "allocation_a",
            "partner_a",
            "status_a",
            "allocation_b",
            "partner_b",
            "status_b",
            "sku",
            "overlap_from",
            "overlap_to",
            "serials_overlapping",
            "later_allocation_at",
            "later_allocation_by",
        ),
        "An overlap of a few serials between a closed Kestrel block and a new Nordhavn block is the root cause of "
        "the duplicate serials (Scenario 1).",
        "Fixing the allocation - not the individual records - prevents the next duplicate.",
        (),
        scenarios=("S1",),
    ),
    CatalogQuery(
        "SQL-15",
        "Duplicate production events",
        "Data integrity",
        "Which events were received more than once under different event identifiers?",
        ("ROW_NUMBER()", "COUNT() OVER", "Natural-key partitioning"),
        ("production_events", "devices", "production_batches"),
        "The natural key (device, stage, timestamp) is the partition. COUNT() OVER finds groups with several "
        "copies and ROW_NUMBER() labels the original (1) and the retransmissions (2+).",
        (
            "batch_number",
            "serial_number",
            "event_type",
            "event_timestamp",
            "event_uid",
            "copy_number",
            "copies",
            "received_at",
        ),
        "Copies arriving ~40 minutes later with new ids indicate a partner retry that regenerated identifiers.",
        "Duplicates inflate output counts; identifying them precisely allows an approved correction.",
        (START, END),
    ),
    CatalogQuery(
        "SQL-16",
        "Partner-reported vs ForgeOps-recorded completions",
        "Reconciliation",
        "Do the partner's daily production totals match what ForgeOps recorded, per line, work order and day?",
        ("Aggregating CTEs", "FULL OUTER JOIN", "COALESCE", "CASE classification"),
        (
            "partner_production_reports",
            "production_events",
            "production_lines",
            "facilities",
            "work_orders",
            "production_batches",
            "manufacturing_partners",
        ),
        "Both sides are aggregated to the same key; FULL OUTER JOIN keeps keys present on only one side, "
        "classified as missing in ForgeOps or missing from the partner report.",
        (
            "production_date",
            "facility_code",
            "line_code",
            "work_order_number",
            "partner_qty",
            "internal_qty",
            "gap",
            "outcome",
        ),
        "Rows with internal_qty NULL and a positive partner_qty for yesterday at FAC-04 mean the data never "
        "arrived (Scenario 3); a partial gap at FAC-03 means events were lost (Scenario 2).",
        "Reconciliation against the partner's books is how data completeness is proven, not assumed.",
        (Param("partner_code", "text", "Partner", default="ACW", choices_sql=PARTNERS), START, END),
        scenarios=("S2", "S3"),
    ),
    CatalogQuery(
        "SQL-17",
        "Production vs shipment per batch",
        "Reconciliation",
        "Did any shipment declare more (or fewer) units than the batch actually completed?",
        ("CTEs", "LEFT JOIN", "COALESCE", "Conditional COUNT", "CASE"),
        (
            "shipment_lines",
            "shipments",
            "production_batches",
            "production_lines",
            "facilities",
            "work_orders",
            "devices",
        ),
        "Shipped quantities are summed per batch and compared with completed quantities; the count of devices "
        "linked to a shipment provides an independent third figure.",
        (
            "batch_number",
            "facility_code",
            "work_order_number",
            "planned_quantity",
            "completed_quantity",
            "scrap_quantity",
            "shipped_qty",
            "shipments",
            "devices_linked_to_shipment",
            "difference",
            "assessment",
        ),
        "Shipped = planned while completed = planned - scrap reveals an ASN built from the plan (Scenario 6).",
        "Over-shipment creates phantom inventory at the distribution centre and customer allocation errors.",
        (START, END),
        scenarios=("S6",),
    ),
    CatalogQuery(
        "SQL-18",
        "Expected vs received production events per batch",
        "Reconciliation",
        "Which batches are missing production events or contain duplicates?",
        ("Multi-level CTE aggregation", "bool_or", "GREATEST", "Arithmetic on aggregates"),
        (
            "production_batches",
            "production_events",
            "partner_production_reports",
            "production_lines",
            "facilities",
            "work_orders",
        ),
        "Per device, the distinct stages received are counted (scrapped devices are complete with SCRAP). The "
        "expected count is the larger of the device-based expectation and 7 x the partner-reported units.",
        (
            "batch_number",
            "facility_code",
            "production_date",
            "batch_status",
            "devices_seen",
            "partner_reported_units",
            "expected_events",
            "received_events",
            "missing_events",
            "duplicate_events",
        ),
        "missing_events equal to expected_events means nothing arrived; a partial gap means a subset was lost.",
        "Event completeness is a prerequisite for trustworthy traceability and output reporting.",
        (START, END, Param("facility_code", "text", "Facility (or ALL)", default="ALL", choices_sql=FACILITIES)),
        scenarios=("S2", "S3"),
    ),
    CatalogQuery(
        "SQL-19",
        "API error-rate burst detection",
        "Integration",
        "When did a partner API start failing, how badly, and when did it recover?",
        ("date_bin() time buckets", "Conditional aggregation", "Rolling window SUM", "Named WINDOW"),
        ("api_request_logs", "partner_integrations"),
        "Requests are grouped in 5-minute buckets; a 6-bucket rolling window gives a 30-minute failure rate that "
        "smooths single errors while exposing bursts.",
        (
            "bucket_start",
            "requests",
            "failures",
            "failure_pct",
            "retries",
            "avg_latency_ms",
            "max_latency_ms",
            "rolling_30min_failure_pct",
            "flag",
        ),
        "A run of BURST buckets with multi-second latency followed by a clean recovery is the signature of a "
        "partner-side outage (Scenario 5).",
        "Establishes the incident window precisely for SLA reporting and partner escalations.",
        (
            Param(
                "integration_code",
                "text",
                "Integration",
                default="KAG-REST-PULL",
                choices_sql="SELECT integration_code FROM partner_integrations ORDER BY 1",
            ),
            Param(
                "start_date",
                "date",
                "From (date)",
                default="ref-13",
                default_sql=(
                    "SELECT (requested_at AT TIME ZONE 'UTC')::date FROM api_request_logs WHERE outcome <> 'SUCCESS' "
                    "GROUP BY 1 ORDER BY count(*) DESC LIMIT 1",
                ),
            ),
            Param(
                "end_date",
                "date",
                "To (date, inclusive)",
                default="ref",
                default_sql=(
                    "SELECT (requested_at AT TIME ZONE 'UTC')::date FROM api_request_logs WHERE outcome <> 'SUCCESS' "
                    "GROUP BY 1 ORDER BY count(*) DESC LIMIT 1",
                ),
            ),
            Param("burst_threshold_pct", "float", "Burst threshold (%)", default=20.0, min=0, max=100),
        ),
        scenarios=("S5",),
        chart={"type": "line", "x": "bucket_start", "y": "failure_pct"},
    ),
    CatalogQuery(
        "SQL-20",
        "Quarantined payload fields vs active schema",
        "Integration",
        "Which fields in the rejected partner records differ from the active schema?",
        ("JSONB (jsonb_object_keys, jsonb_array_elements, ->>)", "LATERAL", "FULL OUTER JOIN", "CASE"),
        ("dead_letter_events", "ingestion_runs", "integration_schemas"),
        "Field names are extracted from the quarantined JSON payloads and compared with the field list stored in "
        "the active schema version. FULL OUTER JOIN shows fields that are new, missing or present.",
        (
            "field_name",
            "schema_version",
            "field_type",
            "expected_canonical_field",
            "required",
            "records_with_field",
            "assessment",
        ),
        "'serial' MISSING and 'serial_number' UNEXPECTED in every record = a renamed column (Scenario 3).",
        "Turns a vague 'the file failed' into an exact change list to agree with the partner.",
        (
            Param(
                "run_uid",
                "text",
                "Ingestion run",
                default_sql=(
                    "SELECT r.run_uid FROM dead_letter_events d JOIN ingestion_runs r ON r.id = d.run_id "
                    "WHERE d.failure_category = 'SCHEMA_VALIDATION' GROUP BY r.run_uid ORDER BY count(*) DESC LIMIT 1",
                    "SELECT run_uid FROM ingestion_runs ORDER BY id DESC LIMIT 1",
                ),
            ),
        ),
        scenarios=("S3",),
    ),
    CatalogQuery(
        "SQL-21",
        "SLA compliance, first response and MTTR by severity",
        "Support analytics",
        "Are we meeting response and resolution SLAs, and how long do incidents take to resolve by severity?",
        ("Timestamp arithmetic (extract epoch)", "FILTER on aggregates", "make_interval", "NULLIF"),
        ("support_tickets",),
        "First response = first_response_at - created_at. MTTR subtracts time paused while waiting for the "
        "partner. Resolution SLA compliance extends the due time by the paused minutes.",
        (
            "severity",
            "tickets",
            "resolved",
            "avg_first_response_min",
            "mttr_min",
            "response_sla_met_pct",
            "resolution_sla_met_pct",
        ),
        "Resolution compliance below 90% for SEV3 shows where the support process needs attention.",
        "SLA metrics are how a support function demonstrates reliability to the business.",
        (Param("start_date", "date", "From (date)", default="ref-29"), END),
    ),
    CatalogQuery(
        "SQL-22",
        "Recurring incidents",
        "Support analytics",
        "Which problems keep coming back, and how quickly?",
        ("COUNT() OVER (PARTITION BY)", "ROW_NUMBER", "LAG on timestamps", "DENSE_RANK"),
        ("support_tickets",),
        "Tickets sharing a recurrence fingerprint are grouped; window functions number the occurrences and "
        "measure the time since the previous one.",
        (
            "recurrence_rank",
            "recurrence_key",
            "category",
            "occurrences",
            "occurrence_number",
            "ticket_number",
            "created_at",
            "status",
            "time_since_previous",
        ),
        "Three Kestrel HTTP 503 incidents within weeks justify a problem record and a partner improvement plan.",
        "Recurrence analysis moves teams from fire-fighting to eliminating root causes.",
        (Param("start_date", "date", "From (date)", default="ref-60"),),
    ),
    CatalogQuery(
        "SQL-23",
        "Daily output anomalies per line (z-score)",
        "Anomaly detection",
        "Which line-days produced unusually little or much compared with that line's own recent history?",
        ("Window AVG / STDDEV_SAMP", "Trailing frame excluding current row", "z-score"),
        ("production_events", "production_lines", "facilities"),
        "For each line-day, the mean and standard deviation of the previous 14 days form a baseline. The z-score "
        "measures how many standard deviations the day deviates.",
        (
            "facility_code",
            "line_code",
            "production_date",
            "completed_units",
            "baseline_avg",
            "baseline_stddev",
            "z_score",
            "flag",
        ),
        "A z-score of -2.5 for FAC03-L01 on the outage day flags the missing events statistically.",
        "Statistical baselines catch problems no fixed threshold would.",
        (
            Param("start_date", "date", "From (date)", default="ref-29"),
            END,
            Param("z_threshold", "float", "Flag when |z| >=", default=2.0, min=0.5, max=10),
        ),
    ),
    CatalogQuery(
        "SQL-24",
        "Optimisation demo (before): non-sargable date filter",
        "Performance",
        "How many events of each type did a line produce on a day? (written the slow way)",
        ("EXPLAIN ANALYZE", "Non-sargable predicate", "Function on an indexed column"),
        ("production_events", "production_lines"),
        "Wrapping event_timestamp in date(...) means PostgreSQL cannot use the (production_line_id, "
        "event_timestamp) index range; it must read every event of the line and evaluate the function per row.",
        ("event_type", "events"),
        "Compare the plan with SQL-25: look for rows removed by filter and the higher buffer count here.",
        "Time-series tables grow fast; one non-sargable predicate in a dashboard query can dominate database load.",
        (
            Param("line_code", "text", "Production line", default="FAC01-L01", choices_sql=LINES),
            Param("production_date", "date", "Day (UTC)", default="ref"),
        ),
        explain_demo=True,
    ),
    CatalogQuery(
        "SQL-25",
        "Optimisation demo (after): sargable range predicate",
        "Performance",
        "Same question as SQL-24, written so the composite index can be used.",
        ("EXPLAIN ANALYZE", "Composite index", "Half-open range [day, day+1)"),
        ("production_events", "production_lines"),
        "A half-open timestamp range on the raw column lets the planner seek directly into "
        "ix_production_events_line_ts (production_line_id, event_timestamp).",
        ("event_type", "events"),
        "Expect an Index Scan / Bitmap Index Scan on ix_production_events_line_ts and far fewer rows examined.",
        "Teaches the single most common query optimisation in operational analytics.",
        (
            Param("line_code", "text", "Production line", default="FAC01-L01", choices_sql=LINES),
            Param("production_date", "date", "Day (UTC)", default="ref"),
        ),
        explain_demo=True,
    ),
    CatalogQuery(
        "SQL-26",
        "Index usage statistics",
        "Performance",
        "Which indexes are actually used by the workload, and which only cost space and write time?",
        ("pg_stat_user_indexes", "Catalog functions (pg_relation_size, pg_get_indexdef)"),
        ("pg_stat_user_indexes (PostgreSQL statistics view)",),
        "PostgreSQL counts index scans per index since statistics were last reset; sizes come from catalog functions.",
        ("table_name", "index_name", "index_scans", "tuples_read", "tuples_fetched", "index_size", "definition"),
        "An index with 0 scans after weeks of production traffic is a candidate for removal (verify first).",
        "Index hygiene keeps write-heavy ingestion fast as data volume grows.",
        (
            Param(
                "table_name",
                "text",
                "Table (or ALL)",
                default="production_events",
                choices_sql="SELECT 'ALL' UNION ALL SELECT tablename FROM pg_tables WHERE schemaname = 'public'",
            ),
        ),
    ),
    CatalogQuery(
        "SQL-27",
        "Devices with firmware not approved for release",
        "Data integrity",
        "Which devices carry firmware that is revoked, pending or unknown for their product?",
        ("NOT EXISTS anti-join", "LEFT JOIN", "COALESCE", "array_agg with slicing"),
        ("devices", "product_models", "production_batches", "production_lines", "facilities", "firmware_releases"),
        "NOT EXISTS keeps devices for which no APPROVED release matches their firmware version; the LEFT JOIN "
        "labels the actual status (REVOKED / PENDING / UNKNOWN).",
        ("facility_code", "sku", "firmware_version", "firmware_status", "devices", "devices_shipped", "sample_serials"),
        "Units on a REVOKED version that are not yet shipped can still be re-flashed; shipped ones need a field "
        "update plan.",
        "Firmware compliance is a release-quality gate and often a regulatory requirement.",
        (),
    ),
)

CATALOG_BY_ID = {q.id: q for q in CATALOG}
