"""Create or complete the local ``.env`` file from ``.env.example``.

Non-destructive by design:
* if ``.env`` does not exist it is created from the template;
* if it exists, only keys that are missing or still hold the ``<generated>``
  placeholder are filled in - existing values are never changed.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from pathlib import Path

from forgeops.paths import DEFAULT_ENV_FILE, PLACEHOLDER, PROJECT_ROOT  # stdlib-only: usable before installation

TEMPLATE = PROJECT_ROOT / ".env.example"


@dataclass
class EnvInitResult:
    path: Path
    created: bool
    generated_keys: list[str] = field(default_factory=list)
    added_keys: list[str] = field(default_factory=list)


def _parse(lines: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        values[key.strip()] = value.strip()
    return values


def _secret() -> str:
    # URL-safe alphabet: safe inside connection strings and .env files.
    return secrets.token_urlsafe(32)


def init_env(target: Path = DEFAULT_ENV_FILE, template: Path = TEMPLATE) -> EnvInitResult:
    template_lines = template.read_text(encoding="utf-8").splitlines()
    if not target.exists():
        generated: list[str] = []
        out: list[str] = []
        for line in template_lines:
            key, sep, value = line.partition("=")
            if sep and not line.lstrip().startswith("#") and value.strip() == PLACEHOLDER:
                out.append(f"{key}={_secret()}")
                generated.append(key.strip())
            else:
                out.append(line)
        target.write_text("\n".join(out) + "\n", encoding="utf-8")
        return EnvInitResult(path=target, created=True, generated_keys=generated)

    existing_lines = target.read_text(encoding="utf-8").splitlines()
    existing = _parse(existing_lines)
    template_values = _parse(template_lines)
    generated, added = [], []
    new_lines: list[str] = []
    for line in existing_lines:
        key, sep, value = line.partition("=")
        if sep and not line.lstrip().startswith("#") and value.strip() == PLACEHOLDER:
            new_lines.append(f"{key}={_secret()}")
            generated.append(key.strip())
        else:
            new_lines.append(line)
    for key, value in template_values.items():
        if key not in existing:
            if value == PLACEHOLDER:
                new_lines.append(f"{key}={_secret()}")
                generated.append(key)
            else:
                new_lines.append(f"{key}={value}")
            added.append(key)
    if generated or added:
        target.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    return EnvInitResult(path=target, created=False, generated_keys=generated, added_keys=added)
