from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Sequence
from uuid import UUID

from instagrapi import Client
from instagrapi.exceptions import LoginRequired

from .schemas import PostPayload

logger = logging.getLogger(__name__)


def login(
    username: str | None = None,
    password: str | None = None,
    sessionid: str | None = None,
    *,
    proxy: str | None = None,
    delay_range: Sequence[float] | None = None,
    settings_path: str | None = None,
) -> Client:
    """Create and return an authenticated Instagrapi client.

    Preference order:
    1. Provided sessionid (cookie)
    2. Persisted settings file (session reuse)
    3. Username/password login
    """

    client = Client()

    if proxy:
        try:
            client.set_proxy(proxy)
            logger.debug("Instagram proxy configured: %s", proxy)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to configure proxy '%s': %s", proxy, exc)

    if delay_range and len(delay_range) == 2:
        client.delay_range = list(delay_range)

    # 1. Attempt login via sessionid
    if sessionid:
        try:
            client.login_by_sessionid(sessionid.strip())
            _persist_settings(client, settings_path)
            return client
        except Exception as exc:  # noqa: BLE001
            logger.warning("SessionID login failed: %s", exc)
            if not username or not password:
                raise RuntimeError("SessionID login failed and username/password not provided") from exc

    # 2. Attempt login using persisted settings file
    if settings_path and username and password:
        settings_file = Path(settings_path)
        if settings_file.exists():
            try:
                session_data = client.load_settings(settings_path)
                if session_data:
                    client.set_settings(session_data)
                client.login(username, password)
                try:
                    client.get_timeline_feed()
                except LoginRequired:
                    logger.info("Stored session invalid; retrying password login with preserved uuids")
                    old_session = client.get_settings()
                    client.set_settings({})
                    if old_session and "uuids" in old_session:
                        client.set_uuids(old_session["uuids"])
                    client.login(username, password)
                _persist_settings(client, settings_path)
                return client
            except Exception as exc:  # noqa: BLE001
                logger.warning("Login via stored session settings failed: %s", exc)

    # 3. Fall back to username/password
    if not username or not password:
        raise ValueError("Instagram username and password are required when session information is unavailable")

    client.login(username, password)
    _persist_settings(client, settings_path)
    return client


def _persist_settings(client: Client, settings_path: str | None) -> None:
    if not settings_path:
        return
    try:
        path = Path(settings_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        client.dump_settings(settings_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to persist session settings to %s: %s", settings_path, exc)


def _normalize_user_id(instagram_user_id: str) -> int:
    try:
        return int(str(instagram_user_id).strip())
    except ValueError as exc:
        raise ValueError("instagram_user_id must be numeric for instagrapi queries") from exc


def resolve_user_id(client: Client, instagram_username: str) -> str:
    """Return the numeric Instagram user ID for a given username."""

    instagram_username = instagram_username.strip()
    if not instagram_username:
        raise ValueError("instagram_username is required to resolve user id")
    user_id = client.user_id_from_username(instagram_username)
    return str(user_id)


def fetch_recent_posts(client: Client, instagram_user_id: str, brand_uuid: UUID, days: int = 7) -> Iterable[PostPayload]:
    """Fetch media from the past `days` days for a given user id."""

    since = datetime.now(timezone.utc) - timedelta(days=days)
    user_id = _normalize_user_id(instagram_user_id)

    try:
        user_info = client.user_info(user_id)
        if getattr(user_info, "is_private", False):
            logger.info("Skipping private or unauthorized account %s", instagram_user_id)
            return
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not fetch user info for %s: %s", instagram_user_id, exc)
        if "Not authorized" in str(exc):
            return
    try:
        medias = client.user_medias(user_id, amount=50)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Primary user_medias failed (%s); falling back to raw API", exc)
        raw_items = _fetch_user_medias_raw(client, user_id, amount=50)
        if not raw_items:
            logger.warning("No media retrieved for user %s", instagram_user_id)
            return
        for item in raw_items:
            payload = _payload_from_raw_item(item, brand_uuid)
            if payload and payload.taken_at >= since:
                yield payload
        return
    for media in medias:
        taken_at = media.taken_at
        if taken_at.tzinfo is None:
            taken_at = taken_at.replace(tzinfo=timezone.utc)
        if taken_at < since:
            continue
        yield PostPayload(
            brand_uuid=brand_uuid,
            instagram_media_id=str(media.pk),
            caption=getattr(media, "caption_text", None),
            permalink=_build_permalink(media),
            like_count=getattr(media, "like_count", None),
            comment_count=getattr(media, "comment_count", None),
            media_type=getattr(media, "media_type", None),
            media_url=_extract_media_url(media),
            taken_at=taken_at,
        )




def _build_permalink(media) -> str | None:
    """Construct a permalink from media attributes when API helper is unavailable."""

    if isinstance(media, dict):
        code = media.get("code") or media.get("shortcode")
        if code:
            return f"https://www.instagram.com/p/{code}/"
        pk = media.get("pk")
        if pk:
            return f"https://www.instagram.com/p/{pk}/"
        return None

    code = getattr(media, "code", None) or getattr(media, "shortcode", None)
    if code:
        return f"https://www.instagram.com/p/{code}/"
    pk = getattr(media, "pk", None)
    if pk:
        return f"https://www.instagram.com/p/{pk}/"
    return None
def _extract_media_url(media) -> str | None:
    media_url = getattr(media, "thumbnail_url", None)
    if media_url:
        return str(media_url)
    resources = getattr(media, "resources", []) or []
    if resources:
        for res in resources:
            url = getattr(res, "thumbnail_url", None) or getattr(res, "url", None)
            if url:
                return str(url)
    direct = getattr(media, "video_url", None)
    return str(direct) if direct else None


def _fetch_user_medias_raw(client: Client, user_id: int, amount: int = 50) -> list[dict]:
    items: list[dict] = []
    next_max_id: str | None = None
    count = max(1, min(amount, 50))

    while len(items) < amount:
        params = {
            "max_id": next_max_id,
            "count": count,
            "rank_token": client.rank_token,
            "ranked_content": "true",
        }
        try:
            response = client.private_request(f"feed/user/{user_id}/", params=params)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Fallback private_request failed: %s", exc)
            break
        items.extend(response.get("items", []))
        next_max_id = response.get("next_max_id")
        if not next_max_id:
            break

    return items[:amount]


def _payload_from_raw_item(item: dict, brand_uuid: UUID) -> PostPayload | None:
    try:
        pk = item.get("pk") or item.get("id")
        if not pk:
            return None
        media_id = str(pk)

        timestamp = item.get("taken_at") or item.get("device_timestamp")
        if not timestamp:
            return None
        taken_at = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)

        caption_dict = item.get("caption") or {}
        caption_text = caption_dict.get("text") if isinstance(caption_dict, dict) else None

        media_type = item.get("media_type")
        permalink = _build_permalink(item)

        like_count = item.get("like_count") or item.get("like_count_response_info", {}).get("count")
        comment_count = item.get("comment_count")

        media_url = None
        if media_type == 2:  # video
            versions = item.get("video_versions") or []
            if versions:
                media_url = sorted(
                    versions, key=lambda o: o.get("height", 0) * o.get("width", 0)
                )[-1].get("url")
        image_versions = item.get("image_versions2", {}).get("candidates", [])
        if not media_url and image_versions:
            media_url = sorted(
                image_versions, key=lambda o: o.get("height", 0) * o.get("width", 0)
            )[-1].get("url")
        if media_type == 8 and not media_url:
            carousel = item.get("carousel_media") or []
            if carousel:
                first = carousel[0]
                candidates = first.get("image_versions2", {}).get("candidates", [])
                if candidates:
                    media_url = candidates[0].get("url")

        return PostPayload(
            brand_uuid=brand_uuid,
            instagram_media_id=media_id,
            caption=caption_text,
            permalink=permalink,
            like_count=like_count,
            comment_count=comment_count,
            media_type=str(media_type) if media_type is not None else None,
            media_url=str(media_url) if media_url else None,
            taken_at=taken_at,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to parse raw media item: %s", exc)
        return None
