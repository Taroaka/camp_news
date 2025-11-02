from __future__ import annotations

from io import BytesIO
from typing import Callable, Iterable, Sequence
from uuid import UUID, NAMESPACE_DNS, uuid5

import pandas as pd

from .schemas import AccountPayload, AccountRow

EXPECTED_COLUMNS = {"brand_uuid", "instagram_user_id", "instagram_username", "follower_count", "is_private"}
REQUIRED_COLUMNS = {"brand_uuid"}


def _normalize_uuid(value) -> UUID:
    if isinstance(value, UUID):
        return value
    if value is None or value == "":
        raise ValueError("brand_uuid is required")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("brand_uuid is required")
        try:
            return UUID(text)
        except ValueError:
            # Allow non-UUID identifiers by deterministically mapping them to UUIDv5
            return uuid5(NAMESPACE_DNS, text)
    raise ValueError("brand_uuid must be convertible to UUID or a non-empty string")


def _normalize_instagram_id(value) -> str | None:
    if value is None or value == "":
        return None
    text = str(value).strip()
    return text or None


def _normalize_username(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_followers(value) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


def _normalize_private(value) -> bool:
    if value is None or value == "":
        return False
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "y", "t"}:
            return True
        if lowered in {"false", "0", "no", "n", "f"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, bool):
        return value
    raise ValueError("is_private must be interpretable as boolean")


def read_accounts_excel(data: bytes | BytesIO) -> Sequence[AccountRow]:
    """Parse an Excel file into account rows."""

    if isinstance(data, BytesIO):
        buffer = data
    else:
        buffer = BytesIO(data)
    df = pd.read_excel(buffer)

    missing = REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(sorted(missing))}")

    for column in EXPECTED_COLUMNS - set(df.columns):
        df[column] = None

    payloads: list[AccountRow] = []
    for _, row in df.iterrows():
        try:
            payloads.append(
                AccountRow(
                    brand_uuid=_normalize_uuid(row["brand_uuid"]),
                    instagram_user_id=_normalize_instagram_id(row["instagram_user_id"]),
                    instagram_username=_normalize_username(row["instagram_username"]),
                    follower_count=_normalize_followers(row["follower_count"]),
                    is_private=_normalize_private(row.get("is_private")),
                )
            )
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"Invalid row detected: {exc}") from exc

    return payloads


def build_account_payloads(rows: Iterable[AccountRow], resolver: Callable[[str], str] | None = None) -> list[AccountPayload]:
    """Convert rows into payloads, resolving missing user IDs when possible."""

    payloads: list[AccountPayload] = []
    missing_without_username: list[AccountRow] = []
    resolved_cache: dict[str, str] = {}

    for row in rows:
        instagram_user_id = row.instagram_user_id
        if (instagram_user_id is None or instagram_user_id == "") and row.instagram_username:
            if resolver is None:
                raise ValueError(
                    "instagram_user_id が欠けている行があります。自動取得には Instagram 認証情報が必要です。"
                )
            key = row.instagram_username
            if key in resolved_cache:
                instagram_user_id = resolved_cache[key]
            else:
                instagram_user_id = resolver(key)
                resolved_cache[key] = instagram_user_id

        if not instagram_user_id:
            missing_without_username.append(row)
            continue

        payloads.append(
            AccountPayload(
                brand_uuid=row.brand_uuid,
                instagram_user_id=str(instagram_user_id),
                instagram_username=row.instagram_username,
                follower_count=row.follower_count,
                is_private=row.is_private,
            )
        )

    if missing_without_username:
        raise ValueError(
            "instagram_user_id も instagram_username も指定されていない行が存在します。Excel を修正してください。"
        )

    return payloads
