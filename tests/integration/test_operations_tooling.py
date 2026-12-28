"""Operational tooling: the CLI safety rails, the batch drop-folder scheduler, simulated live traffic and the
installation verifier (including starting the MCP server over stdio exactly as Claude Code does)."""

import pytest

from forgeops.cli import main as cli
from forgeops.config import get_settings

pytestmark = pytest.mark.integration


def test_reset_refuses_without_the_exact_confirmation(seeded_database, capsys):
    assert cli(["reset-db"]) == 2
    assert cli(["reset-db", "--confirm", "yes"]) == 2
    assert "Refusing to reset" in capsys.readouterr().err


def test_seed_command_is_idempotent(seeded_database, capsys):
    assert cli(["seed", "--profile", "small"]) == 0
    assert '"status": "skipped"' in capsys.readouterr().out


def test_config_and_database_checks(seeded_database, capsys):
    assert cli(["check-config"]) == 0
    assert cli(["db-check"]) == 0
    assert cli(["migration-status"]) == 0
    captured = capsys.readouterr()
    settings = get_settings()
    for secret in (settings.jwt_secret, settings.db_app_password, settings.partner_master_secret):
        value = secret.get_secret_value()
        assert value and value not in captured.out and value not in captured.err  # never printed raw


def test_drop_folder_files_are_ingested_and_moved_never_deleted(seeded_database, tmp_path):
    from forgeops.db.session import app_session
    from forgeops.partnersync import partner_formats as fmt
    from forgeops.partnersync.scheduler import scan_drop_folder
    from forgeops.partnersync.simulator import generate_live_devices

    with app_session() as session:
        events, _ = generate_live_devices(session, "ACW", 1, facility_code="FAC-03")
        session.rollback()
    folder = tmp_path / "ACW"
    folder.mkdir()
    good = folder / "ACW_FAC-03_dropped_events.csv"
    good.write_bytes(fmt.to_csv([fmt.acw_event_v2(e, -360) for e in events], fmt.ACW_EVENT_V2_HEADER))
    (folder / "notes.txt").write_text("not a partner file", encoding="utf-8")

    results = scan_drop_folder(tmp_path)
    assert [r["file"] for r in results] == [good.name]
    assert results[0]["accepted"] == len(events)
    assert not good.exists()
    assert list((folder / "processed").glob("ACW_FAC-03_dropped_events*.csv"))
    assert (folder / "notes.txt").exists()  # unrelated files are left alone


def test_simulated_partner_traffic_uses_the_real_connectors(seeded_database):
    from forgeops.ops import simulate_partner_traffic

    results = simulate_partner_traffic(kag_pages=1, stream_devices=1, webhook_devices=1)
    assert set(results) == {"KAG", "SPA", "NDS"}
    assert results["KAG"].get("pages_fetched", 0) >= 1 or "skipped" in results["KAG"]


def test_installation_verifier_reports_every_area(seeded_database):
    from forgeops.ops import run_verification

    checks = run_verification(services=False, mcp=False)
    by_name = {c.name: c for c in checks}
    assert {"Interpreter version", "Pinned dependencies", "Connectivity (3 roles)", "Migration status"} <= set(by_name)
    failures = [c for c in checks if c.status == "FAIL"]
    assert failures == [], failures


@pytest.mark.slow
def test_mcp_server_starts_over_stdio(seeded_database):
    from forgeops.ops import check_mcp_server

    checks = []
    check_mcp_server(checks)
    assert checks[0].status == "OK", checks[0].detail
    assert "12 tools" in checks[0].detail
