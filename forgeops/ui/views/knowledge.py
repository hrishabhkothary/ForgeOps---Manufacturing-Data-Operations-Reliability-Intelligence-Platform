"""Knowledge Base: searchable runbooks and SOPs."""

from __future__ import annotations

import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, header, is_admin


def render() -> None:
    header("Knowledge Base", "Operational runbooks and SOPs (PostgreSQL full-text search). ResolveIQ searches the "
                             "same articles.")
    c = st.columns([3, 1, 1])
    query = c[0].text_input("Search", placeholder="e.g. schema change, duplicate serial, reprocess dead letter")
    data = call(lambda: api.get("/api/v1/kb/articles", q=query or None, limit=50)) or {"items": [], "categories": []}
    category = c[1].selectbox("Category", ["All", *data["categories"]])
    if is_admin() and c[2].button("Reload from files"):
        result = call(lambda: api.post("/api/v1/kb/reload"))
        if result:
            st.success(f"{result['articles']} article(s) loaded.")
    items = [a for a in data["items"] if category == "All" or a["category"] == category]
    if not items:
        st.info("No articles found." + ("" if query else " Load them with: python -m forgeops.cli kb-load"))
        return
    left, right = st.columns([1, 2])
    with left:
        labels = {a["slug"]: f"{a['title']}  \n{a['category']}" for a in items}
        slug = st.radio("Articles", list(labels), format_func=lambda s: labels[s].split("  \n")[0],
                        label_visibility="collapsed")
        for a in items:
            if a["slug"] == slug and a.get("snippet") and query:
                st.caption(a["snippet"])
    with right:
        article = call(lambda: api.get(f"/api/v1/kb/articles/{slug}"))
        if article:
            st.caption(f"{article['category']} · tags: {', '.join(article['tags'])} · source {article['source_path']}")
            st.markdown(article["content"])
