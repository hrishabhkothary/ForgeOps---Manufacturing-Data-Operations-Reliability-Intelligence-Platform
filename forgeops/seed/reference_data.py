"""Reference data for the fictional "Helioform Electronics" manufacturing network.

Every company, person and product here is fictional. Cities are real places used
only to give facilities realistic time zones. Any resemblance to real organisations
is coincidental.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from forgeops.db.enums import (
    ComponentType,
    FirmwareStatus,
    IntegrationDirection,
    IntegrationMethod,
    LineType,
    PartnerType,
    ProductFamily,
    RecordType,
    Role,
)

COMPANY = "Helioform Electronics (fictional)"

REGIONS = [(1, "AMER", "Americas"), (2, "EMEA", "Europe, Middle East & Africa"), (3, "APAC", "Asia Pacific")]


@dataclass(frozen=True)
class PartnerDef:
    code: str
    name: str
    partner_type: PartnerType
    region: str
    method: IntegrationMethod
    email: str
    onboarded: date


PARTNERS = [
    PartnerDef(
        "KAG",
        "Kestrel Assembly Group",
        PartnerType.EMS,
        "APAC",
        IntegrationMethod.REST_API,
        "integration-desk@kestrel-assembly.example",
        date(2023, 3, 14),
    ),
    PartnerDef(
        "ACW",
        "Altamira Circuit Works",
        PartnerType.EMS,
        "AMER",
        IntegrationMethod.CSV_BATCH,
        "mes-support@altamira-cw.example",
        date(2022, 9, 1),
    ),
    PartnerDef(
        "NDS",
        "Nordhavn Device Systems",
        PartnerType.ODM,
        "EMEA",
        IntegrationMethod.WEBHOOK,
        "b2b-integrations@nordhavn-ds.example",
        date(2024, 1, 22),
    ),
    PartnerDef(
        "SPA",
        "Sundara Precision Assembly",
        PartnerType.EMS,
        "APAC",
        IntegrationMethod.EVENT_STREAM,
        "data-exchange@sundara-pa.example",
        date(2024, 6, 10),
    ),
]


@dataclass(frozen=True)
class FacilityDef:
    code: str
    name: str
    partner: str
    region: str
    country: str
    city: str
    timezone: str
    capacity: int
    products: tuple[str, ...]


FACILITIES = [
    FacilityDef(
        "FAC-01",
        "Kestrel Penang Assembly Plant",
        "KAG",
        "APAC",
        "Malaysia",
        "Penang",
        "Asia/Kuala_Lumpur",
        900,
        ("HLB-P2", "HLW-S3"),
    ),
    FacilityDef(
        "FAC-02",
        "Kestrel Ho Chi Minh City Plant",
        "KAG",
        "APAC",
        "Vietnam",
        "Ho Chi Minh City",
        "Asia/Ho_Chi_Minh",
        700,
        ("HLB-P2",),
    ),
    FacilityDef(
        "FAC-03",
        "Altamira Guadalajara Works",
        "ACW",
        "AMER",
        "Mexico",
        "Guadalajara",
        "America/Mexico_City",
        800,
        ("HLT-11", "HLH-M1"),
    ),
    FacilityDef(
        "FAC-04",
        "Altamira Monterrey Works",
        "ACW",
        "AMER",
        "Mexico",
        "Monterrey",
        "America/Monterrey",
        650,
        ("HLT-11",),
    ),
    FacilityDef(
        "FAC-05",
        "Nordhavn Wroclaw Facility",
        "NDS",
        "EMEA",
        "Poland",
        "Wroclaw",
        "Europe/Warsaw",
        600,
        ("HLB-P2", "HLP-X2"),
    ),
    FacilityDef(
        "FAC-06", "Nordhavn Brno Facility", "NDS", "EMEA", "Czechia", "Brno", "Europe/Prague", 500, ("HLH-M1",)
    ),
    FacilityDef(
        "FAC-07", "Sundara Chennai Campus", "SPA", "APAC", "India", "Chennai", "Asia/Kolkata", 850, ("HLW-S3", "HLP-X2")
    ),
    FacilityDef("FAC-08", "Sundara Pune Campus", "SPA", "APAC", "India", "Pune", "Asia/Kolkata", 750, ("HLW-S3",)),
]
FACILITY_BY_CODE = {f.code: f for f in FACILITIES}

LINES_PER_FACILITY = 3
LINE_TYPES = [LineType.MIXED, LineType.FINAL_ASSEMBLY, LineType.MIXED]
LINE_CAPACITY = [55, 48, 42]


@dataclass(frozen=True)
class ProductDef:
    sku: str
    name: str
    family: ProductFamily
    prefix: str


PRODUCTS = [
    ProductDef("HLW-S3", "Helio Watch S3", ProductFamily.WEARABLE, "HW3"),
    ProductDef("HLT-11", "Helio Tab 11", ProductFamily.TABLET, "HT1"),
    ProductDef("HLB-P2", "Helio Buds Pro 2", ProductFamily.AUDIO, "HB2"),
    ProductDef("HLH-M1", "Helio Hub Mini", ProductFamily.SMART_HOME, "HH1"),
    ProductDef("HLP-X2", "Helio Phone X2", ProductFamily.PHONE, "HP2"),
]
PRODUCT_BY_SKU = {p.sku: p for p in PRODUCTS}

# (sku, version, status, days before anchor it was released)
FIRMWARE = [
    ("HLB-P2", "2.3.0", FirmwareStatus.APPROVED, 140),
    ("HLB-P2", "2.4.1", FirmwareStatus.APPROVED, 60),
    ("HLW-S3", "3.0.9", FirmwareStatus.REVOKED, 120),
    ("HLW-S3", "3.1.0", FirmwareStatus.APPROVED, 90),
    ("HLW-S3", "3.1.2", FirmwareStatus.APPROVED, 45),
    ("HLT-11", "5.2.0", FirmwareStatus.APPROVED, 150),
    ("HLT-11", "5.3.1", FirmwareStatus.APPROVED, 50),
    ("HLH-M1", "1.8.4", FirmwareStatus.APPROVED, 75),
    ("HLH-M1", "1.9.0-rc1", FirmwareStatus.PENDING, 5),
    ("HLP-X2", "7.0.3", FirmwareStatus.APPROVED, 110),
    ("HLP-X2", "7.1.0", FirmwareStatus.APPROVED, 40),
]
CURRENT_FIRMWARE = {"HLB-P2": "2.4.1", "HLW-S3": "3.1.2", "HLT-11": "5.3.1", "HLH-M1": "1.8.4", "HLP-X2": "7.1.0"}

SUPPLIERS = {
    ComponentType.SOC: "Vantor Silicon Ltd.",
    ComponentType.PCB: "Meridel Circuit Boards",
    ComponentType.BATTERY: "Ampera Cell Technologies",
    ComponentType.ENCLOSURE: "Formaxis Enclosures",
    ComponentType.MAINBOARD_ASSEMBLY: "In-house sub-assembly",
}

DESTINATIONS = ["DC-RTM", "DC-LAX", "DC-SIN", "DC-FRA", "DC-DXB"]
CARRIERS = ["Polaris Freight", "BlueWake Logistics", "Strato Air Cargo"]


@dataclass(frozen=True)
class IntegrationDef:
    code: str
    partner: str
    name: str
    method: IntegrationMethod
    direction: IntegrationDirection
    record_types: tuple[RecordType, ...]
    endpoint: str
    latency_sla_min: int
    frequency_min: int


INTEGRATIONS = [
    IntegrationDef(
        "KAG-REST-PULL",
        "KAG",
        "Kestrel production-events API (polled)",
        IntegrationMethod.REST_API,
        IntegrationDirection.OUTBOUND_PULL,
        (RecordType.PRODUCTION_EVENT,),
        "simulator://kag/v2/production-events",
        30,
        5,
    ),
    IntegrationDef(
        "ACW-CSV-BATCH",
        "ACW",
        "Altamira daily MES export (CSV drop folder / upload)",
        IntegrationMethod.CSV_BATCH,
        IntegrationDirection.INBOUND_PUSH,
        (RecordType.PRODUCTION_EVENT, RecordType.PRODUCTION_SUMMARY),
        "dropfolder://data/inbound/ACW",
        27 * 60,
        24 * 60,
    ),
    IntegrationDef(
        "NDS-WEBHOOK",
        "NDS",
        "Nordhavn signed webhooks",
        IntegrationMethod.WEBHOOK,
        IntegrationDirection.INBOUND_PUSH,
        (RecordType.PRODUCTION_EVENT, RecordType.SERIAL_MANIFEST, RecordType.SHIPMENT_NOTICE),
        "/api/v1/partnersync/webhooks/NDS",
        15,
        15,
    ),
    IntegrationDef(
        "SPA-EVENT-STREAM",
        "SPA",
        "Sundara production event stream",
        IntegrationMethod.EVENT_STREAM,
        IntegrationDirection.INBOUND_PUSH,
        (RecordType.PRODUCTION_EVENT,),
        "stream://spa/production-events",
        30,
        15,
    ),
    IntegrationDef(
        "SPA-JSON-UPLOAD",
        "SPA",
        "Sundara daily JSON export (upload)",
        IntegrationMethod.JSON_UPLOAD,
        IntegrationDirection.INBOUND_PUSH,
        (RecordType.PRODUCTION_SUMMARY, RecordType.PRODUCTION_EVENT),
        "/api/v1/partnersync/uploads",
        27 * 60,
        24 * 60,
    ),
]


@dataclass(frozen=True)
class UserDef:
    username: str
    full_name: str
    email: str
    role: Role
    partner: str | None = None
    service_account: bool = False


USERS = [
    UserDef("admin", "Morgan Hale", "morgan.hale@helioform.example", Role.ADMIN),
    UserDef("analyst", "Priya Raman", "priya.raman@helioform.example", Role.TECHNICAL_ANALYST),
    UserDef("analyst2", "Daniel Okafor", "daniel.okafor@helioform.example", Role.TECHNICAL_ANALYST),
    UserDef("analyst3", "Elena Varga", "elena.varga@helioform.example", Role.TECHNICAL_ANALYST),
    UserDef("ops.viewer", "Samuel Ortiz", "samuel.ortiz@helioform.example", Role.OPERATIONS_VIEWER),
    UserDef("partner.acw", "Lucia Romero", "lucia.romero@altamira-cw.example", Role.PARTNER_VIEWER, "ACW"),
    UserDef("partner.nds", "Jonas Lindqvist", "jonas.lindqvist@nordhavn-ds.example", Role.PARTNER_VIEWER, "NDS"),
    UserDef(
        "svc.resolveiq-mcp",
        "ResolveIQ MCP service",
        "svc.resolveiq-mcp@helioform.example",
        Role.TECHNICAL_ANALYST,
        service_account=True,
    ),
]
