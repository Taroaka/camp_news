from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class InstagramAccount(Base):
    __tablename__ = "instagram_accounts"
    __table_args__ = (
        UniqueConstraint("brand_uuid", name="uq_accounts_brand"),
        UniqueConstraint("instagram_user_id", name="uq_accounts_instagram_user"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    brand_uuid: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    instagram_user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    instagram_username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    follower_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_private: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    posts: Mapped[list["InstagramPost"]] = relationship("InstagramPost", back_populates="account")


class InstagramPost(Base):
    __tablename__ = "instagram_posts"
    __table_args__ = (
        UniqueConstraint("instagram_media_id", name="uq_posts_media_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    brand_uuid: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("instagram_accounts.brand_uuid"), nullable=False)
    instagram_media_id: Mapped[str] = mapped_column(String(64), nullable=False)
    caption: Mapped[str | None] = mapped_column(Text, nullable=True)
    permalink: Mapped[str | None] = mapped_column(String(512), nullable=True)
    like_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comment_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    media_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    media_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    taken_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    summarized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    account: Mapped[InstagramAccount] = relationship("InstagramAccount", back_populates="posts", viewonly=True)
    batch_links: Mapped[list["NewsBatchPost"]] = relationship(
        "NewsBatchPost", back_populates="post", cascade="all, delete-orphan"
    )
    news_batches: Mapped[list["InstagramNewsBatch"]] = relationship(
        "InstagramNewsBatch", secondary="news_batch_posts", back_populates="instagram_posts", viewonly=True
    )


class InstagramNewsBatch(Base):
    __tablename__ = "instagram_news_batches"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    post_links: Mapped[list["NewsBatchPost"]] = relationship(
        "NewsBatchPost", back_populates="batch", cascade="all, delete-orphan"
    )
    instagram_posts: Mapped[list["InstagramPost"]] = relationship(
        "InstagramPost", secondary="news_batch_posts", back_populates="news_batches", viewonly=True
    )


class NewsBatchPost(Base):
    __tablename__ = "news_batch_posts"

    news_batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instagram_news_batches.id", ondelete="CASCADE"), primary_key=True
    )
    post_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("instagram_posts.id", ondelete="CASCADE"), primary_key=True
    )
    added_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)

    batch: Mapped[InstagramNewsBatch] = relationship("InstagramNewsBatch", back_populates="post_links")
    post: Mapped[InstagramPost] = relationship("InstagramPost", back_populates="batch_links")
