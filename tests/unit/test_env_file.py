"""`.env` initialisation is non-destructive: it creates, completes and never overwrites user values."""

import pytest

from forgeops.envfile import init_env

pytestmark = pytest.mark.unit

TEMPLATE = """# comment
FORGEOPS_DB_HOST=localhost
FORGEOPS_JWT_SECRET=<generated>
FORGEOPS_PARTNER_MASTER_SECRET=<generated>
ANTHROPIC_API_KEY=
"""


def test_creates_env_with_generated_secrets(tmp_path):
    template = tmp_path / ".env.example"
    template.write_text(TEMPLATE, encoding="utf-8")
    target = tmp_path / ".env"
    result = init_env(target, template)
    assert result.created
    text = target.read_text(encoding="utf-8")
    assert "<generated>" not in text
    assert set(result.generated_keys) == {"FORGEOPS_JWT_SECRET", "FORGEOPS_PARTNER_MASTER_SECRET"}
    secret = next(line for line in text.splitlines() if line.startswith("FORGEOPS_JWT_SECRET=")).split("=", 1)[1]
    assert len(secret) >= 32
    assert "ANTHROPIC_API_KEY=\n" in text or text.rstrip().endswith("ANTHROPIC_API_KEY=")  # never invented


def test_existing_values_are_never_overwritten(tmp_path):
    template = tmp_path / ".env.example"
    template.write_text(TEMPLATE + "FORGEOPS_NEW_SETTING=1\n", encoding="utf-8")
    target = tmp_path / ".env"
    target.write_text(
        "FORGEOPS_DB_HOST=db.internal\nFORGEOPS_JWT_SECRET=keep-me-please-0123456789abcdef\n", encoding="utf-8"
    )
    result = init_env(target, template)
    text = target.read_text(encoding="utf-8")
    assert not result.created
    assert "FORGEOPS_DB_HOST=db.internal" in text
    assert "FORGEOPS_JWT_SECRET=keep-me-please-0123456789abcdef" in text
    assert "FORGEOPS_NEW_SETTING=1" in text  # missing keys are added
    assert "FORGEOPS_PARTNER_MASTER_SECRET" in result.generated_keys


def test_second_run_changes_nothing(tmp_path):
    template = tmp_path / ".env.example"
    template.write_text(TEMPLATE, encoding="utf-8")
    target = tmp_path / ".env"
    init_env(target, template)
    before = target.read_text(encoding="utf-8")
    result = init_env(target, template)
    assert not result.created and not result.generated_keys and not result.added_keys
    assert target.read_text(encoding="utf-8") == before
