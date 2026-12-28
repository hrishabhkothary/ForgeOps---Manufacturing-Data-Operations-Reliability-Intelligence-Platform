"""Visual system: validated categorical palette, status colours, chart chrome and formatting.

Palette rules (see docs/03_Module_Reporting_and_Analytics.md):
* categorical hues are assigned in a FIXED order and bound to the entity (a facility is
  always the same colour, whatever is filtered) - never cycled or recoloured by rank;
* one series = slot 1 for every mark; status colours are reserved for state and always
  appear with an icon + label;
* one y-axis per chart, hairline grid, thin marks, a table view under every chart.
"""

from __future__ import annotations

from typing import Any

import plotly.graph_objects as go

SURFACE = "#ffffff"
PAGE = "#f9f9f9"
INK = "#191919"
INK_2 = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'

# Validated categorical order (light surface).
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
NEUTRAL = "#a3a3a3"

STATUS = {"good": "#0aac23", "warning": "#fbb315", "serious": "#f18a59", "critical": "#dc3c3d", "neutral": "#8a8a8a"}

FACILITY_ORDER = [f"FAC-0{i}" for i in range(1, 9)]
PARTNER_ORDER = ["KAG", "ACW", "NDS", "SPA"]


def entity_color(entity: str, order: list[str]) -> str:
    """Colour bound to the entity's fixed position, independent of what is currently shown."""
    if entity in order:
        index = order.index(entity)
        return SERIES[index] if index < len(SERIES) else NEUTRAL
    return NEUTRAL


def color_map(order: list[str]) -> dict[str, str]:
    return {e: entity_color(e, order) for e in order}


FACILITY_COLORS = color_map(FACILITY_ORDER)
PARTNER_COLORS = color_map(PARTNER_ORDER)

HEALTH_STATUS = {  # state -> (status role, icon, label)
    "HEALTHY": ("good", "✅", "Healthy"),
    "DEGRADED": ("warning", "⚠️", "Degraded"),
    "STALE": ("serious", "⏸️", "Stale"),
    "DOWN": ("critical", "⛔", "Down"),
    "UNKNOWN": ("neutral", "❔", "Unknown"),
}
SEVERITY_STATUS = {
    "SEV1": ("critical", "🔴"),
    "SEV2": ("serious", "🟠"),
    "SEV3": ("warning", "🟡"),
    "SEV4": ("neutral", "⚪"),
    "CRITICAL": ("critical", "🔴"),
    "HIGH": ("serious", "🟠"),
    "MEDIUM": ("warning", "🟡"),
    "LOW": ("neutral", "⚪"),
}
SLA_STATUS = {
    "MET": ("good", "✅"),
    "ON_TRACK": ("good", "🟢"),
    "AT_RISK": ("warning", "⚠️"),
    "BREACHED": ("critical", "⛔"),
    "PAUSED": ("neutral", "⏸️"),
}


def badge(state: str | None, mapping: dict[str, tuple]) -> str:
    """Icon + label text (never colour alone)."""
    if not state:
        return "-"
    entry = mapping.get(state)
    icon = entry[1] if entry and len(entry) > 1 else "•"
    label = entry[2] if entry and len(entry) > 2 else state.replace("_", " ").title()
    return f"{icon} {label}"


def style_figure(
    fig: go.Figure, *, height: int = 320, y_title: str | None = None, x_title: str | None = None, legend: bool = True
) -> go.Figure:
    fig.update_layout(
        height=height,
        margin={"l": 8, "r": 8, "t": 30, "b": 8},
        paper_bgcolor=SURFACE,
        plot_bgcolor=SURFACE,
        font={"family": FONT, "color": INK_2, "size": 12},
        hoverlabel={"font": {"family": FONT}},
        showlegend=legend,
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0, "title": None},
        bargap=0.35,
        bargroupgap=0.08,
        barcornerradius=4,
        hovermode="closest",
    )
    fig.update_xaxes(showgrid=False, linecolor=AXIS, ticks="", title=x_title, title_font={"color": INK_2})
    fig.update_yaxes(
        gridcolor=GRID,
        gridwidth=1,
        zeroline=True,
        zerolinecolor=AXIS,
        linecolor=AXIS,
        title=y_title,
        title_font={"color": INK_2},
        rangemode="tozero",
    )
    fig.update_traces(selector={"type": "bar"}, marker_line_color=SURFACE, marker_line_width=1)
    fig.update_traces(selector={"type": "scatter"}, line={"width": 2}, marker={"size": 8})
    return fig


def fmt_int(value: Any) -> str:
    return "-" if value is None else f"{int(value):,}"


def fmt_pct(value: Any) -> str:
    return "-" if value is None else f"{float(value):.1f}%"


def fmt_minutes(value: Any) -> str:
    if value is None:
        return "-"
    minutes = float(value)
    if abs(minutes) < 90:
        return f"{minutes:.0f} min"
    if abs(minutes) < 60 * 48:
        return f"{minutes / 60:.1f} h"
    return f"{minutes / 1440:.1f} d"


CSS = f"""
<style>
  .block-container {{ padding-top: 1.6rem; padding-bottom: 2rem; max-width: 1500px; }}
  [data-testid="stMetricValue"] {{ font-size: 1.55rem; }}
  [data-testid="stMetricLabel"] p {{ color: {INK_2}; font-size: 0.82rem; }}
  .fo-banner {{ border-left: 4px solid {SERIES[0]}; background: #f4f8fd; padding: .6rem .9rem; border-radius: 4px;
               margin-bottom: .6rem; color: {INK}; }}
  .fo-banner.offline {{ border-left-color: {STATUS["neutral"]}; background: #f6f6f6; }}
  .fo-banner.live {{ border-left-color: {STATUS["good"]}; background: #f2fbf3; }}
  .fo-banner.warn {{ border-left-color: {STATUS["warning"]}; background: #fffaf0; }}
  .fo-card {{ border: 1px solid rgba(11,11,11,0.10); border-radius: 8px; padding: .75rem .9rem; background: {SURFACE};
             height: 100%; }}
  .fo-card h4 {{ margin: 0 0 .25rem 0; font-size: .95rem; color: {INK}; }}
  .fo-muted {{ color: {INK_2}; font-size: .82rem; }}
  .fo-ref {{ font-family: ui-monospace, Consolas, monospace; font-size: .8rem; background: #eef2f7; padding: 0 .3rem;
            border-radius: 3px; }}
</style>
"""
