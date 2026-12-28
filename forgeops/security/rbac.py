"""Role-based access control.

Permissions are defined in code (reviewable, testable) and mapped to the four
platform roles. Partner viewers are additionally *scoped* to their own partner's
data via :attr:`Principal.partner_scope`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from forgeops.common.errors import PermissionDeniedError
from forgeops.db.enums import AuditSource, Role


class Permission(StrEnum):
    DASHBOARD_READ = "dashboard:read"
    MANUFACTURING_READ = "manufacturing:read"
    INCIDENTS_READ = "incidents:read"
    INCIDENTS_WRITE = "incidents:write"
    RCA_READ = "rca:read"
    RCA_WRITE = "rca:write"
    RCA_APPROVE = "rca:approve"
    DQ_READ = "dq:read"
    DQ_RUN = "dq:run"
    DQ_MANAGE = "dq:manage"
    PARTNERSYNC_READ = "partnersync:read"
    PARTNERSYNC_INGEST = "partnersync:ingest"
    PARTNERSYNC_REPROCESS = "partnersync:reprocess"
    PARTNERSYNC_SCHEMA_MANAGE = "partnersync:schema_manage"
    RECONCILIATION_READ = "reconciliation:read"
    RECONCILIATION_RUN = "reconciliation:run"
    SQLLAB_CATALOG = "sqllab:catalog"
    SQLLAB_ADHOC = "sqllab:adhoc"
    RESOLVEIQ_USE = "resolveiq:use"
    KB_READ = "kb:read"
    AUDIT_READ = "audit:read"
    SETTINGS_MANAGE = "settings:manage"
    USERS_MANAGE = "users:manage"


P = Permission
_VIEW = {
    P.DASHBOARD_READ,
    P.MANUFACTURING_READ,
    P.INCIDENTS_READ,
    P.RCA_READ,
    P.DQ_READ,
    P.PARTNERSYNC_READ,
    P.RECONCILIATION_READ,
    P.KB_READ,
}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.ADMIN: frozenset(Permission),
    Role.TECHNICAL_ANALYST: frozenset(
        _VIEW
        | {
            P.INCIDENTS_WRITE,
            P.RCA_WRITE,
            P.DQ_RUN,
            P.DQ_MANAGE,
            P.PARTNERSYNC_INGEST,
            P.PARTNERSYNC_REPROCESS,
            P.RECONCILIATION_RUN,
            P.SQLLAB_CATALOG,
            P.SQLLAB_ADHOC,
            P.RESOLVEIQ_USE,
        }
    ),
    Role.OPERATIONS_VIEWER: frozenset(_VIEW | {P.SQLLAB_CATALOG}),
    # Partner viewers see only their own partner's operational data; no SQL, AI or audit access.
    Role.PARTNER_VIEWER: frozenset(
        {
            P.DASHBOARD_READ,
            P.MANUFACTURING_READ,
            P.INCIDENTS_READ,
            P.DQ_READ,
            P.PARTNERSYNC_READ,
            P.RECONCILIATION_READ,
            P.KB_READ,
        }
    ),
}

ROLE_DESCRIPTIONS = {
    Role.ADMIN: "Full access including user management, SLA/data-quality configuration, schema approval, audit logs.",
    Role.TECHNICAL_ANALYST: "Investigates incidents: manages tickets and RCAs, runs data-quality checks, ingestion, "
    "reprocessing, reconciliation, SQL Lab (catalog + ad-hoc read-only) and ResolveIQ.",
    Role.OPERATIONS_VIEWER: "Read-only operational visibility plus approved SQL Lab catalog queries.",
    Role.PARTNER_VIEWER: "Read-only view restricted to the user's own manufacturing partner.",
}


@dataclass(frozen=True)
class Principal:
    user_id: int | None
    username: str
    full_name: str
    role: Role
    partner_id: int | None = None
    source: AuditSource = AuditSource.API
    token_jti: str | None = None
    permissions: frozenset[Permission] = field(default=frozenset())

    def __post_init__(self) -> None:
        if not self.permissions:
            object.__setattr__(self, "permissions", ROLE_PERMISSIONS[self.role])

    def can(self, permission: Permission) -> bool:
        return permission in self.permissions

    def require(self, permission: Permission) -> None:
        if not self.can(permission):
            raise PermissionDeniedError(
                f"Role {self.role.value} does not have permission '{permission.value}'",
                details={"required_permission": permission.value},
            )

    @property
    def partner_scope(self) -> int | None:
        """Partner id the principal is restricted to (None = all partners)."""
        return self.partner_id if self.role == Role.PARTNER_VIEWER else None

    def can_see_partner(self, partner_id: int | None) -> bool:
        scope = self.partner_scope
        return scope is None or partner_id == scope

    def with_source(self, source: AuditSource) -> Principal:
        return Principal(
            self.user_id,
            self.username,
            self.full_name,
            self.role,
            self.partner_id,
            source,
            self.token_jti,
            self.permissions,
        )


SYSTEM_PRINCIPAL = Principal(
    user_id=None, username="system", full_name="ForgeOps System", role=Role.ADMIN, source=AuditSource.SYSTEM
)
