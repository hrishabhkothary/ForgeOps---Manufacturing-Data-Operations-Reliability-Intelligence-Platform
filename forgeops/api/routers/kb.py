"""Knowledge base (runbooks / SOPs)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from forgeops.api.deps import get_db, require
from forgeops.audit.service import record_audit
from forgeops.knowledge import service
from forgeops.security.rbac import Permission, Principal

router = APIRouter(prefix="/api/v1/kb", tags=["Knowledge base"])
READ = require(Permission.KB_READ)


@router.get("/articles", summary="Search or list runbooks (PostgreSQL full-text search)")
def articles(
    q: str | None = Query(None, max_length=300),
    category: str | None = None,
    limit: int = Query(20, le=100),
    _: Principal = Depends(READ),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    items = (
        service.search_articles(session, q or "", limit=limit, category=category)
        if q
        else service.list_articles(session, category)
    )
    return {"items": items, "categories": service.categories(session)}


@router.get("/articles/{slug}", summary="Get one knowledge-base article")
def article(slug: str, _: Principal = Depends(READ), session: Session = Depends(get_db)) -> dict[str, Any]:
    a = service.get_article(session, slug)
    return {
        "slug": a.slug,
        "title": a.title,
        "category": a.category,
        "tags": a.tags,
        "summary": a.summary,
        "content": a.content,
        "source_path": a.source_path,
        "updated_at": a.updated_at,
    }


@router.post("/reload", summary="Reload runbooks from knowledge_base/*.md (administrators)")
def reload(
    principal: Principal = Depends(require(Permission.SETTINGS_MANAGE)), session: Session = Depends(get_db)
) -> dict[str, int]:
    count = service.load_articles_from_disk(session)
    record_audit(session, actor=principal, action="kb.reload", entity_type="kb", details={"articles": count})
    session.commit()
    return {"articles": count}
