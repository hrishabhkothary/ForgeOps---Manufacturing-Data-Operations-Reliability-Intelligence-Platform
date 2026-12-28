"""Project paths and the secret placeholder (standard library only).

Kept free of third-party imports so that ``python -m forgeops.cli init-env`` can create the ``.env`` file with a
plain Python installation, before the virtual environment and dependencies exist (setup guide, Step 5).
"""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"
PLACEHOLDER = "<generated>"
