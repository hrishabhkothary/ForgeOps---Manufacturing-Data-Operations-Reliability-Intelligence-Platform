"""Scheduled batch ingestion: process partner files dropped in ``<inbound_dir>/<PARTNER>/``.

Processed files are moved to ``processed/`` (or ``failed/``) next to them - files are
never deleted. The scheduler also retries dead-letter entries whose backoff has elapsed.

Run once:          python -m forgeops.cli batch-ingest --once
Run continuously:  python -m forgeops.cli batch-ingest --interval 300
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from forgeops.common.errors import ForgeOpsError
from forgeops.config import get_settings
from forgeops.db.enums import AuditSource, Role
from forgeops.security.rbac import Principal

log = logging.getLogger(__name__)

SCHEDULER_PRINCIPAL = Principal(user_id=None, username="scheduler", full_name="Batch Scheduler",
                                role=Role.TECHNICAL_ANALYST, source=AuditSource.SYSTEM)


def _move(path: Path, folder: str) -> Path:
    target_dir = path.parent / folder
    target_dir.mkdir(exist_ok=True)
    target = target_dir / path.name
    if target.exists():
        target = target_dir / f"{path.stem}.{int(time.time())}{path.suffix}"
    shutil.move(str(path), str(target))
    return target


def scan_drop_folder(base: Path | None = None) -> list[dict[str, Any]]:
    from forgeops.db.session import app_session
    from forgeops.partnersync.connectors import ingest_file

    base = base or get_settings().inbound_path
    results: list[dict[str, Any]] = []
    if not base.exists():
        return results
    for partner_dir in sorted(p for p in base.iterdir() if p.is_dir()):
        partner_code = partner_dir.name.upper()
        for path in sorted(partner_dir.iterdir()):
            if not path.is_file() or path.suffix.lower() not in (".csv", ".json"):
                continue
            try:
                with app_session() as session:
                    outcome = ingest_file(session, SCHEDULER_PRINCIPAL, partner_code, path.name, path.read_bytes())
                    session.commit()
                moved = _move(path, "processed")
                results.append({"file": path.name, "partner": partner_code, "moved_to": str(moved),
                                **outcome.as_dict()})
            except (ForgeOpsError, OSError, ValueError) as exc:
                log.warning("Batch file %s failed: %s", path, exc)
                moved = _move(path, "failed")
                results.append({"file": path.name, "partner": partner_code, "error": str(exc),
                                "moved_to": str(moved)})
    return results


def retry_due_dead_letters() -> dict[str, Any]:
    from forgeops.db.session import app_session
    from forgeops.partnersync.dlq import process_due_retries

    with app_session() as session:
        result = process_due_retries(session, SCHEDULER_PRINCIPAL)
        session.commit()
    return result


def run_once() -> dict[str, Any]:
    files = scan_drop_folder()
    retries = retry_due_dead_letters()
    log.info("Scheduler cycle: %d file(s) processed, %s", len(files), retries)
    return {"files": files, "dlq_retries": retries}


def run_scheduler(*, once: bool = False, interval: int | None = None) -> None:
    interval = interval or get_settings().scheduler_interval_seconds
    while True:
        try:
            result = run_once()
            print(f"Processed {len(result['files'])} file(s); dead-letter retries: {result['dlq_retries']}")
        except Exception:  # keep the loop alive; the error is logged
            log.exception("Scheduler cycle failed")
        if once:
            return
        time.sleep(interval)


class BackgroundScheduler:
    """Optional in-process scheduler thread (enabled with FORGEOPS_SCHEDULER_ENABLED=true)."""

    def __init__(self, interval: int):
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="forgeops-scheduler", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                run_once()
            except Exception:
                log.exception("Background scheduler cycle failed")
