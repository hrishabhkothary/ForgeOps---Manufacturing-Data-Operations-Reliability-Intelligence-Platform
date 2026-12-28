"""Load Markdown runbooks from ``knowledge_base/`` and search them (tsvector + ts_rank).

Each file starts with a small front-matter block::

    ---
    title: Handling partner schema changes
    category: PartnerSync
    tags: schema, drift, dead-letter
    summary: One-line description used in search results.
    ---
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from forgeops.common.errors import NotFoundError
from forgeops.config import PROJECT_ROOT
from forgeops.db.models import KnowledgeArticle

KB_DIR = PROJECT_ROOT / "knowledge_base"


def parse_article(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    body = raw
    if raw.startswith("---"):
        _, front, body = raw.split("---", 2)
        for line in front.strip().splitlines():
            if ":" in line:
                key, _, value = line.partition(":")
                meta[key.strip().lower()] = value.strip()
    title = meta.get("title") or path.stem.replace("-", " ").title()
    return {
        "slug": path.stem.lower(),
        "title": title,
        "category": meta.get("category", "General"),
        "tags": [t.strip() for t in meta.get("tags", "").split(",") if t.strip()],
        "summary": meta.get("summary", ""),
        "content": body.strip(),
        "source_path": str(path.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        "content_sha256": hashlib.sha256(raw.encode()).hexdigest(),
    }


def load_articles_from_disk(session: Session, directory: Path = KB_DIR) -> int:
    if not directory.exists():
        return 0
    count = 0
    for path in sorted(directory.glob("*.md")):
        data = parse_article(path)
        existing = session.scalar(select(KnowledgeArticle).where(KnowledgeArticle.slug == data["slug"]))
        if existing is None:
            session.add(KnowledgeArticle(**data))
        elif existing.content_sha256 != data["content_sha256"]:
            for key, value in data.items():
                setattr(existing, key, value)
        count += 1
    session.flush()
    return count


def search_articles(
    session: Session, query: str, *, limit: int = 5, category: str | None = None
) -> list[dict[str, Any]]:
    query = (query or "").strip()
    if not query:
        return list_articles(session, category=category)[:limit]
    sql = text("""
        WITH q AS (SELECT websearch_to_tsquery('english', :q) AS tsq,
                          -- "any word" query built from the stemmed lexemes (quoted, so it is always valid syntax)
                          to_tsquery('simple', coalesce((SELECT string_agg(quote_literal(l), ' | ')
                                                           FROM unnest(tsvector_to_array(to_tsvector('english', :q)))
                                                                AS l), '')) AS any_tsq)
        SELECT a.slug, a.title, a.category, a.tags, a.summary, a.source_path,
               round(greatest(ts_rank(a.search_vector, q.tsq), ts_rank(a.search_vector, q.any_tsq) * 0.5)::numeric, 4)
                   AS score,
               ts_headline('english', a.content, q.any_tsq,
                           'MaxFragments=2, MaxWords=28, MinWords=12, StartSel=**, StopSel=**') AS snippet
          FROM kb_articles a, q
         WHERE (a.search_vector @@ q.tsq OR a.search_vector @@ q.any_tsq)
           AND (CAST(:category AS text) IS NULL OR a.category = :category)
         ORDER BY score DESC, a.title
         LIMIT :limit""")
    rows = session.execute(sql, {"q": query, "limit": limit, "category": category}).mappings()
    return [dict(r) for r in rows]


def list_articles(session: Session, category: str | None = None) -> list[dict[str, Any]]:
    stmt = select(KnowledgeArticle).order_by(KnowledgeArticle.category, KnowledgeArticle.title)
    if category:
        stmt = stmt.where(KnowledgeArticle.category == category)
    return [
        {
            "slug": a.slug,
            "title": a.title,
            "category": a.category,
            "tags": a.tags,
            "summary": a.summary,
            "source_path": a.source_path,
            "score": None,
            "snippet": a.summary,
        }
        for a in session.scalars(stmt)
    ]


def get_article(session: Session, slug: str) -> KnowledgeArticle:
    article = session.scalar(select(KnowledgeArticle).where(KnowledgeArticle.slug == slug))
    if article is None:
        raise NotFoundError(f"Knowledge-base article '{slug}' not found")
    return article


def categories(session: Session) -> list[str]:
    return [
        c
        for (c,) in session.execute(
            select(KnowledgeArticle.category)
            .group_by(KnowledgeArticle.category)
            .order_by(func.min(KnowledgeArticle.category))
        )
    ]
