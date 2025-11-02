from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Iterable, Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from .models import (
    InstagramAccount,
    InstagramNewsBatch,
    InstagramPost,
    NewsBatchPost,
)
from .schemas import (
    AccountPayload,
    NewsBatchCreatePayload,
    NewsBatchUpdatePayload,
    PostPayload,
)


def upsert_accounts(session: Session, accounts: Sequence[AccountPayload]) -> Counter:
    """Upsert Instagram accounts, returning counts keyed by outcome."""

    counter: Counter[str] = Counter()
    if not accounts:
        return counter

    insert_stmt = insert(InstagramAccount).values(
        [
            {
                "brand_uuid": payload.brand_uuid,
                "instagram_user_id": payload.instagram_user_id,
                "instagram_username": payload.instagram_username,
                "follower_count": payload.follower_count,
                "is_private": payload.is_private,
            }
            for payload in accounts
        ]
    )

    update_dict = {
        "instagram_username": insert_stmt.excluded.instagram_username,
        "follower_count": insert_stmt.excluded.follower_count,
        "is_private": insert_stmt.excluded.is_private,
    }

    result = session.execute(
        insert_stmt.on_conflict_do_update(
            constraint="uq_accounts_instagram_user",
            set_=update_dict,
        )
    )
    processed = result.rowcount if result.rowcount is not None else len(accounts)
    counter["processed"] += processed
    # SQLAlchemy cannot differentiate inserted vs updated rows in PostgreSQL easily here
    return counter


def list_accounts(session: Session) -> list[InstagramAccount]:
    """Return all tracked accounts ordered by brand UUID."""

    stmt = select(InstagramAccount).order_by(InstagramAccount.brand_uuid)
    return list(session.scalars(stmt))


def list_posts(session: Session, limit: int = 100) -> list[InstagramPost]:
    """Return recent Instagram posts for inspection."""

    stmt = (
        select(InstagramPost)
        .options(selectinload(InstagramPost.account))
        .order_by(InstagramPost.taken_at.desc())
        .limit(limit)
    )
    return list(session.scalars(stmt))


def bulk_insert_posts(session: Session, posts: Iterable[PostPayload]) -> int:
    """Insert posts for the corresponding accounts, ignoring duplicates."""

    payloads = list(posts)
    if not payloads:
        return 0

    insert_stmt = insert(InstagramPost).values(
        [
            {
                "brand_uuid": payload.brand_uuid,
                "instagram_media_id": payload.instagram_media_id,
                "caption": payload.caption,
                "permalink": payload.permalink,
                "like_count": payload.like_count,
                "comment_count": payload.comment_count,
                "media_type": payload.media_type,
                "media_url": payload.media_url,
                "taken_at": payload.taken_at,
            }
            for payload in payloads
        ]
    )

    session.execute(insert_stmt.on_conflict_do_nothing(constraint="uq_posts_media_id"))
    return len(payloads)


def list_posts_between(session: Session, start: datetime, end: datetime) -> list[InstagramPost]:
    """Return posts within the inclusive datetime window."""

    stmt = (
        select(InstagramPost)
        .options(selectinload(InstagramPost.account))
        .where(InstagramPost.taken_at >= start)
        .where(InstagramPost.taken_at <= end)
        .order_by(InstagramPost.taken_at.desc())
    )
    return list(session.scalars(stmt))


def list_news_batches(session: Session) -> list[InstagramNewsBatch]:
    """Return news batches ordered by creation date."""

    stmt = (
        select(InstagramNewsBatch)
        .options(selectinload(InstagramNewsBatch.post_links).selectinload(NewsBatchPost.post))
        .order_by(InstagramNewsBatch.created_at.desc())
    )
    return list(session.scalars(stmt))


def create_news_batch(session: Session, payload: NewsBatchCreatePayload) -> InstagramNewsBatch:
    """Create and return a news batch."""

    batch = InstagramNewsBatch(
        title=payload.title,
        draft=payload.draft,
        status=payload.status,
        period_start=payload.period_start,
        period_end=payload.period_end,
        created_by=payload.created_by,
    )
    session.add(batch)
    session.flush()
    return batch


def update_news_batch(
    session: Session, batch_id: UUID, payload: NewsBatchUpdatePayload
) -> InstagramNewsBatch:
    """Patch mutable fields of a news batch."""

    batch = session.get(InstagramNewsBatch, batch_id)
    if batch is None:
        raise ValueError("News batch not found")

    if payload.title is not None:
        batch.title = payload.title
    if payload.draft is not None:
        batch.draft = payload.draft
    if payload.status is not None:
        batch.status = payload.status
    if payload.created_by is not None:
        batch.created_by = payload.created_by

    return batch


def set_news_batch_posts(session: Session, batch_id: UUID, post_ids: Sequence[int]) -> InstagramNewsBatch:
    """Replace posts associated with a batch and flag summarized state."""

    batch = session.get(InstagramNewsBatch, batch_id)
    if batch is None:
        raise ValueError("News batch not found")

    desired = set(post_ids)
    current_links = {link.post_id: link for link in list(batch.post_links)}

    # Remove stale links
    for post_id, link in current_links.items():
        if post_id not in desired:
            session.delete(link)
            post = session.get(InstagramPost, post_id)
            if post is not None:
                remaining = session.scalar(
                    select(NewsBatchPost).where(NewsBatchPost.post_id == post_id).limit(1)
                )
                if remaining is None:
                    post.summarized = False

    # Add missing links
    missing_ids = desired - set(current_links.keys())
    if missing_ids:
        posts = session.scalars(
            select(InstagramPost).where(InstagramPost.id.in_(missing_ids))
        ).all()
        found_ids = {post.id for post in posts}
        for post in posts:
            batch.post_links.append(NewsBatchPost(post=post))
            post.summarized = True

        not_found = missing_ids - found_ids
        if not_found:
            raise ValueError(
                f"Posts not found for ids: {', '.join(str(value) for value in sorted(not_found))}"
            )

    batch.updated_at = datetime.utcnow()
    return batch
