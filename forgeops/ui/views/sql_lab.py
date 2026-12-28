"""SQL Investigation Lab: catalog of investigations, parameterised execution, EXPLAIN, ad-hoc SQL."""

from __future__ import annotations

from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, can, chart, header, table
from forgeops.ui.theme import FACILITY_COLORS, SERIES


def render() -> None:
    header(
        "SQL Investigation Lab",
        "27 executable investigations - joins, CTEs, recursive CTEs, window functions, "
        "reconciliation and query optimisation - run on the read-only database role.",
    )
    tabs = st.tabs(["Investigation catalog", "Ad-hoc SQL", "Run history"])
    with tabs[0]:
        catalog()
    with tabs[1]:
        adhoc()
    with tabs[2]:
        history()


def catalog() -> None:
    queries = call(lambda: api.get("/api/v1/sqllab/queries")) or []
    if not queries:
        return
    c = st.columns([1.2, 1.2, 2])
    categories = sorted({q["category"] for q in queries})
    category = c[0].selectbox("Category", ["All", *categories], key="sl_cat")
    scenario = c[1].selectbox("Demo scenario", ["All", "S1", "S2", "S3", "S4", "S5", "S6", "S7"], key="sl_sc")
    concept = c[2].text_input("Concept contains", placeholder="e.g. LAG, RECURSIVE, FULL OUTER", key="sl_concept")
    shown = [
        q
        for q in queries
        if (category == "All" or q["category"] == category)
        and (scenario == "All" or scenario in q["scenarios"])
        and (not concept or any(concept.lower() in x.lower() for x in q["concepts"]))
    ]
    labels = {q["id"]: f"{q['id']} · {q['title']}" for q in shown}
    if not shown:
        st.info("No investigation matches the filters.")
        return
    qid = st.selectbox("Investigation", list(labels), format_func=lambda i: labels[i], key="sl_query")
    q = call(lambda: api.get(f"/api/v1/sqllab/queries/{qid}"))
    if not q:
        return
    left, right = st.columns([1.15, 1])
    with left:
        st.markdown(f"**Business question.** {q['business_question']}")
        st.markdown("**SQL concepts:** " + " · ".join(f"`{x}`" for x in q["concepts"]))
        st.markdown("**Tables:** " + ", ".join(q["tables"]))
        st.markdown(f"**How it works.** {q['explanation']}")
        st.markdown(f"**Why it matters.** {q['relevance']}")
        st.markdown(f"**Interpretation.** {q['interpretation']}")
        st.markdown("**Expected output:** " + ", ".join(f"`{c}`" for c in q["expected_output"]))
    with right:
        st.code(q["sql"], language="sql")
    with st.form(f"sl_form_{qid}", border=True):
        values = {}
        if q["parameters"]:
            cols = st.columns(min(4, len(q["parameters"])))
            for i, p in enumerate(q["parameters"]):
                col = cols[i % len(cols)]
                default = p["default"]
                if p["type"] == "date":
                    values[p["name"]] = col.date_input(
                        p["label"], value=date.fromisoformat(str(default)[:10]) if default else date.today()
                    )
                elif p["type"] in ("int", "float") and not p["choices"]:
                    values[p["name"]] = col.number_input(
                        p["label"],
                        value=float(default or 0) if p["type"] == "float" else int(default or 0),
                        min_value=p["min"],
                        max_value=p["max"],
                    )
                elif p["choices"]:
                    opts = [str(x) for x in p["choices"]]
                    values[p["name"]] = col.selectbox(
                        p["label"], opts, index=opts.index(str(default)) if str(default) in opts else 0
                    )
                else:
                    values[p["name"]] = col.text_input(p["label"], value=str(default or ""))
        else:
            st.caption("This investigation has no parameters.")
        ticket = st.text_input("Attach result to ticket (optional, e.g. FOPS-INC-001050)")
        b1, b2 = st.columns(2)
        run = b1.form_submit_button("Execute", type="primary")
        explain = b2.form_submit_button("EXPLAIN ANALYZE")
    if run or explain:
        params = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in values.items()}
        result = call(
            lambda: api.post(
                f"/api/v1/sqllab/queries/{qid}/execute",
                {"parameters": params, "explain": bool(explain), "ticket_number": ticket.strip().upper() or None},
            ),
            spinner="Executing...",
        )
        if result:
            st.session_state[f"sl_result_{qid}"] = result
    result = st.session_state.get(f"sl_result_{qid}")
    if result:
        show_result(q, result)


def show_result(q: dict, r: dict) -> None:
    st.caption(
        f"Run {r['run_uid']} · {r['duration_ms']} ms · parameters {r['parameters']}"
        + (" · " + "; ".join(r["notes"]) if r.get("notes") else "")
    )
    if r.get("plan_summary"):
        s = r["plan_summary"]
        c = st.columns(5)
        c[0].metric("Execution time", f"{s['execution_time_ms']:.2f} ms", border=True)
        c[1].metric("Planning time", f"{s['planning_time_ms']:.2f} ms", border=True)
        c[2].metric("Rows removed by filter", f"{s['rows_removed_by_filter']:,}", border=True)
        c[3].metric("Buffer blocks touched", f"{s['shared_blocks']:,}", border=True)
        c[4].metric("Sequential scans", ", ".join(s["sequential_scans"]) or "none", border=True)
        st.markdown("**Indexes used:** " + (", ".join(f"`{i}`" for i in s["indexes_used"]) or "none"))
        nodes = pd.DataFrame(s["nodes"])
        nodes["node_type"] = nodes.apply(lambda n: "  " * int(n["depth"]) + str(n["node_type"]), axis=1)
        table(nodes.drop(columns=["depth"]), key=f"sl_plan_{r['run_uid']}")
        with st.expander("Raw JSON plan"):
            st.json(r["plan"])
        return
    df = pd.DataFrame(r["rows"], columns=r["columns"])
    st.markdown(f"**{r['row_count']} row(s)**")
    spec = q.get("chart")
    if spec and not df.empty and spec["x"] in df and spec["y"] in df:
        df_chart = df.copy()
        if spec["type"] == "bar":
            colors = [
                FACILITY_COLORS.get(x, SERIES[0]) if spec["x"] == "facility_code" else SERIES[0]
                for x in df_chart[spec["x"]]
            ]
            fig = go.Figure(
                go.Bar(
                    x=df_chart[spec["x"]],
                    y=df_chart[spec["y"]],
                    marker_color=colors,
                    hovertemplate="%{x}: %{y}<extra></extra>",
                )
            )
            chart(fig, df_chart, key=f"sl_chart_{r['run_uid']}", legend=False, height=300)
        elif spec.get("color") and spec["color"] in df_chart:
            fig = go.Figure()
            for name in sorted(df_chart[spec["color"]].unique())[:8]:
                sub = df_chart[df_chart[spec["color"]] == name]
                fig.add_trace(
                    go.Scatter(
                        x=sub[spec["x"]],
                        y=sub[spec["y"]],
                        name=str(name),
                        mode="lines+markers",
                        line_color=FACILITY_COLORS.get(name, SERIES[0]),
                    )
                )
            chart(fig, df_chart, key=f"sl_chart_{r['run_uid']}", height=300)
        else:
            fig = go.Figure(
                go.Scatter(x=df_chart[spec["x"]], y=df_chart[spec["y"]], mode="lines+markers", line_color=SERIES[0])
            )
            chart(fig, df_chart, key=f"sl_chart_{r['run_uid']}", legend=False, height=300)
    table(df, key=f"sl_rows_{r['run_uid']}", download=f"{q['id']}_{r['run_uid']}.csv", height=380)


def adhoc() -> None:
    if not can("sqllab:adhoc"):
        st.info("Ad-hoc SQL is available to technical analysts and administrators.")
        return
    st.markdown(
        "<div class='fo-banner'>Read-only by design: queries run as the <b>forgeops_readonly</b> role in a "
        "READ ONLY transaction with a statement timeout; only a single SELECT / WITH / EXPLAIN statement is "
        "accepted and credential columns are not readable. Every execution is audited.</div>",
        unsafe_allow_html=True,
    )
    sql = st.text_area(
        "SQL",
        height=180,
        key="sl_adhoc_sql",
        value="SELECT f.facility_code, count(*) AS events\n  FROM production_events pe\n  JOIN "
        "production_lines l ON l.id = pe.production_line_id\n  JOIN facilities f ON f.id = "
        "l.facility_id\n GROUP BY f.facility_code\n ORDER BY events DESC",
    )
    ticket = st.text_input("Attach to ticket (optional)", key="sl_adhoc_ticket")
    if st.button("Run", type="primary", key="sl_adhoc_run"):
        result = call(
            lambda: api.post("/api/v1/sqllab/adhoc", {"sql": sql, "ticket_number": ticket.strip().upper() or None}),
            spinner="Executing...",
        )
        if result:
            st.caption(f"Run {result['run_uid']} · {result['row_count']} row(s) · {result['duration_ms']} ms")
            table(
                pd.DataFrame(result["rows"], columns=result["columns"]),
                key="sl_adhoc_rows",
                download="adhoc_result.csv",
                height=380,
            )


def history() -> None:
    mine = st.toggle("Only my runs", key="sl_mine")
    rows = call(lambda: api.get("/api/v1/sqllab/runs", mine=mine, limit=200)) or []
    table(rows, key="sl_history", height=420, download="sql_runs.csv")
