"""Master/reference data: regions, partners, facilities, lines, products, firmware."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, SmallInteger, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from forgeops.db.base import Base, TimestampMixin, enum_column
from forgeops.db.enums import (
    FacilityStatus,
    FirmwareStatus,
    IntegrationMethod,
    LifecycleStatus,
    LineStatus,
    LineType,
    PartnerStatus,
    PartnerType,
    ProductFamily,
)


class Region(Base):
    """Geographic region that groups facilities."""

    __tablename__ = "regions"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)
    name: Mapped[str] = mapped_column(String(80))


class ManufacturingPartner(TimestampMixin, Base):
    """A fictional contract manufacturer (EMS partner) building devices for the fictional brand owner."""

    __tablename__ = "manufacturing_partners"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    partner_code: Mapped[str] = mapped_column(String(8), unique=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.id", ondelete="RESTRICT"), index=True)
    partner_type: Mapped[PartnerType] = mapped_column(enum_column(PartnerType, "partner_type"))
    status: Mapped[PartnerStatus] = mapped_column(enum_column(PartnerStatus, "partner_status"))
    primary_integration_method: Mapped[IntegrationMethod] = mapped_column(
        enum_column(IntegrationMethod, "partner_integration_method")
    )
    contact_email: Mapped[str] = mapped_column(String(160))
    onboarded_on: Mapped[date] = mapped_column(Date)

    region: Mapped[Region] = relationship()
    facilities: Mapped[list[Facility]] = relationship(back_populates="partner")


class Facility(TimestampMixin, Base):
    """A partner manufacturing site (fictional) with its local timezone and region."""

    __tablename__ = "facilities"
    __table_args__ = (CheckConstraint("daily_capacity_units > 0", name="capacity_positive"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    facility_code: Mapped[str] = mapped_column(String(10), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    partner_id: Mapped[int] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"), index=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.id", ondelete="RESTRICT"), index=True)
    country: Mapped[str] = mapped_column(String(60))
    city: Mapped[str] = mapped_column(String(80))
    timezone: Mapped[str] = mapped_column(String(40))
    status: Mapped[FacilityStatus] = mapped_column(enum_column(FacilityStatus, "facility_status"))
    daily_capacity_units: Mapped[int] = mapped_column(Integer)

    partner: Mapped[ManufacturingPartner] = relationship(back_populates="facilities")
    region: Mapped[Region] = relationship()
    lines: Mapped[list[ProductionLine]] = relationship(back_populates="facility")


class ProductionLine(TimestampMixin, Base):
    """An assembly line within a facility; production events are recorded at its stations."""

    __tablename__ = "production_lines"
    __table_args__ = (CheckConstraint("design_capacity_per_hour > 0", name="line_capacity_positive"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    line_code: Mapped[str] = mapped_column(String(16), unique=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facilities.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    line_type: Mapped[LineType] = mapped_column(enum_column(LineType, "line_type"))
    status: Mapped[LineStatus] = mapped_column(enum_column(LineStatus, "line_status"))
    design_capacity_per_hour: Mapped[int] = mapped_column(Integer)

    facility: Mapped[Facility] = relationship(back_populates="lines")


class ProductModel(Base):
    """A fictional product model and its serial-number prefix."""

    __tablename__ = "product_models"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    product_family: Mapped[ProductFamily] = mapped_column(enum_column(ProductFamily, "product_family"))
    serial_prefix: Mapped[str] = mapped_column(String(4), unique=True)
    status: Mapped[LifecycleStatus] = mapped_column(enum_column(LifecycleStatus, "product_lifecycle"))


class FirmwareRelease(Base):
    """Firmware version per product model and its approval status (DQ-012 checks flashed firmware)."""

    __tablename__ = "firmware_releases"
    __table_args__ = (UniqueConstraint("product_model_id", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_model_id: Mapped[int] = mapped_column(ForeignKey("product_models.id", ondelete="RESTRICT"), index=True)
    version: Mapped[str] = mapped_column(String(20))
    status: Mapped[FirmwareStatus] = mapped_column(enum_column(FirmwareStatus, "firmware_status"))
    released_at: Mapped[datetime]
