from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional
from uuid import UUID


@dataclass(slots=True)
class AccountRow:
    brand_uuid: UUID
    instagram_user_id: Optional[str]
    instagram_username: Optional[str]
    follower_count: Optional[int]
    is_private: bool = False


@dataclass(slots=True)
class AccountPayload:
    brand_uuid: UUID
    instagram_user_id: str
    instagram_username: Optional[str]
    follower_count: Optional[int]
    is_private: bool = False


@dataclass(slots=True)
class PostPayload:
    brand_uuid: UUID
    instagram_media_id: str
    caption: Optional[str]
    permalink: Optional[str]
    like_count: Optional[int]
    comment_count: Optional[int]
    media_type: Optional[str]
    media_url: Optional[str]
    taken_at: datetime


@dataclass(slots=True)
class NewsBatchCreatePayload:
    period_start: date
    period_end: date
    title: Optional[str] = None
    draft: Optional[str] = None
    status: str = "draft"
    created_by: Optional[str] = None


@dataclass(slots=True)
class NewsBatchUpdatePayload:
    title: Optional[str] = None
    draft: Optional[str] = None
    status: Optional[str] = None
    created_by: Optional[str] = None
