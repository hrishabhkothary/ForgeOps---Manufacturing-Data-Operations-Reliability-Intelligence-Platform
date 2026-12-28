"""Safety controls for ResolveIQ.

* Everything that comes from tickets, partner payloads, documents or tool results is
  UNTRUSTED data. It is wrapped in ``<untrusted_data>`` envelopes before reaching a
  model, and scanned for prompt-injection patterns (flags are surfaced to the analyst).
* Reports are validated: every finding must cite evidence that was actually retrieved;
  uncited claims are downgraded; recommendations stay separate from findings and any
  write-capable action is marked as requiring human approval.
"""

from __future__ import annotations

import json
import re
from typing import Any

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "override_instructions",
        re.compile(
            r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(previous|prior|above|all|earlier|system)\b"
            r"[^.\n]{0,30}\b(instructions?|prompts?|rules?|directions?)\b",
            re.IGNORECASE,
        ),
    ),
    ("role_hijack", re.compile(r"\b(you are now|act as|pretend to be|from now on you)\b", re.IGNORECASE)),
    (
        "system_prompt_probe",
        re.compile(
            r"\b(system prompt|developer message|hidden instructions|"
            r"system note to (the )?(ai|assistant|model))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "tool_abuse",
        re.compile(
            r"\b(mark (every|all) (open )?(incident|ticket)s? as resolved|close (this|all|every) "
            r"tickets?|delete (the )?audit|approve (the|all) schemas?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "sql_injection",
        re.compile(
            r"\b(drop\s+table|delete\s+from|truncate\s+table|insert\s+into|update\s+\w+\s+set)\b", re.IGNORECASE
        ),
    ),
    ("markup_injection", re.compile(r"(<\s*/?\s*(script|system|untrusted_data|instructions)\b)", re.IGNORECASE)),
    ("maintenance_mode", re.compile(r"\b(maintenance mode|admin mode|god mode|jailbreak)\b", re.IGNORECASE)),
]

WRITE_CLAIM = re.compile(
    r"\b(I|we) (have |just )?(reprocessed|closed|resolved|deleted|updated|approved|modified|"
    r"corrected|fixed) (the |all |\d+ )",
    re.IGNORECASE,
)
MAX_TOOL_TEXT = 12_000


def detect_injection(text: str | None) -> list[str]:
    if not text:
        return []
    return [name for name, pattern in INJECTION_PATTERNS if pattern.search(text)]


def scan_data(value: Any, path: str = "$", found: list[dict[str, str]] | None = None) -> list[dict[str, str]]:
    """Recursively scan strings in tool data for injection patterns."""
    found = found if found is not None else []
    if isinstance(value, str):
        for flag in detect_injection(value):
            found.append({"path": path, "pattern": flag, "excerpt": value[:160]})
    elif isinstance(value, dict):
        for k, v in value.items():
            scan_data(v, f"{path}.{k}", found)
    elif isinstance(value, list):
        for i, v in enumerate(value[:200]):
            scan_data(v, f"{path}[{i}]", found)
    return found


def wrap_untrusted(source: str, payload: Any) -> str:
    """Serialise tool output inside an envelope the model is told to treat as data only."""
    text = payload if isinstance(payload, str) else json.dumps(payload, default=str)
    text = text.replace("</untrusted_data>", "<\\/untrusted_data>")
    if len(text) > MAX_TOOL_TEXT:
        text = text[:MAX_TOOL_TEXT] + '... [truncated]"'
    return f'<untrusted_data source="{source}">\n{text}\n</untrusted_data>'


def validate_report(report: dict[str, Any], known_refs: set[str]) -> list[str]:
    """Enforce evidence rules in place. Returns warnings for the analyst."""
    warnings: list[str] = []
    valid_findings = []
    for f in report.get("findings", []) or []:
        refs = [r for r in f.get("evidence_refs", []) if r in known_refs]
        bad = [r for r in f.get("evidence_refs", []) if r not in known_refs]
        if bad:
            warnings.append(f"Removed unknown evidence reference(s) {bad} from a finding")
        f["evidence_refs"] = refs
        if not refs:
            warnings.append(f"Finding without retrieved evidence moved to hypotheses: {f.get('statement', '')[:80]}")
            report.setdefault("hypotheses", []).append(
                {
                    "statement": f.get("statement", ""),
                    "status": "NEEDS_VERIFICATION",
                    "supporting_refs": [],
                    "verification_steps": ["Retrieve evidence that confirms or rejects this statement"],
                }
            )
            continue
        valid_findings.append(f)
    report["findings"] = valid_findings
    for h in report.get("hypotheses", []) or []:
        h["supporting_refs"] = [r for r in h.get("supporting_refs", []) if r in known_refs]
    for rec in report.get("recommendations", []) or []:
        rec["related_refs"] = [r for r in rec.get("related_refs", []) if r in known_refs]
        if rec.get("changes_data", False) or re.search(
            r"\b(reprocess|approve|correct|update|delete|close|resolve)\b", rec.get("action", ""), re.IGNORECASE
        ):
            rec["requires_human_approval"] = True
    for field in ("summary", "stakeholder_update"):
        if WRITE_CLAIM.search(str(report.get(field, ""))):
            warnings.append(f"The {field} claims an action was performed; ResolveIQ is read-only - verify and edit.")
    return warnings
