from __future__ import annotations

import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from uuid import UUID

import streamlit as st

import requests

from pydantic import ValidationError

from camp_news import crud
from camp_news.config import Settings, get_settings
from camp_news.db import ensure_schema, session_scope
from camp_news.excel_import import build_account_payloads, read_accounts_excel
from camp_news.instagram_service import fetch_recent_posts, login, resolve_user_id
from camp_news import news_generation
from camp_news.schemas import NewsBatchCreatePayload, NewsBatchUpdatePayload


st.set_page_config(page_title="Camp News", layout="wide")

ensure_schema()

page = st.sidebar.radio("操作を選択", ("アカウント登録", "ニュース取得", "データ閲覧", "自動ニュース生成"))


def _delay_range(settings: Settings) -> Optional[Tuple[float, float]]:
    if settings.instagram_delay_min is not None and settings.instagram_delay_max is not None:
        return (settings.instagram_delay_min, settings.instagram_delay_max)
    return None


def _download_media_assets(posts: List, timeout: float = 15.0) -> tuple[Optional[Path], list[dict]]:
    if not posts:
        return None, []

    media_dir = Path(tempfile.mkdtemp(prefix="camp_news_media_"))
    saved: list[dict] = []
    for post in posts:
        url = getattr(post, "media_url", None)
        if not url:
            continue
        try:
            response = requests.get(url, timeout=timeout)
            response.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            st.warning(f"画像の取得に失敗しました: {exc}")
            continue

        suffix = ".jpg"
        if "?" in url:
            url_path = url.split("?")[0]
        else:
            url_path = url
        _, _, extension = url_path.rpartition(".")
        if extension.lower() in {"jpg", "jpeg", "png", "webp"}:
            suffix = f".{extension.lower()}"

        filename = f"{post.instagram_media_id}{suffix}"
        file_path = media_dir / filename
        file_path.write_bytes(response.content)
        saved.append({
            "post_id": post.id,
            "media_id": post.instagram_media_id,
            "path": str(file_path),
        })

    if not saved:
        shutil.rmtree(media_dir, ignore_errors=True)
        return None, []

    return media_dir, saved


def _cleanup_media_dir(media_dir: Optional[Path]) -> None:
    if media_dir and media_dir.exists():
        shutil.rmtree(media_dir, ignore_errors=True)


if page == "アカウント登録":
    st.header("Instagramアカウント登録")
    st.write("キャンプブランドのアカウント情報を含むExcelファイルをアップロードしてください。")
    st.caption("必須列: brand_uuid と (instagram_user_id または instagram_username) / 任意列: follower_count")

    default_settings = get_settings()

    with st.expander("instagram_user_id を自動取得する場合は認証情報を入力してください"):
        resolve_username = st.text_input(
            "Instagramユーザー名", value=default_settings.instagram_username or "", key="account_resolve_username"
        )
        resolve_password = st.text_input(
            "Instagramパスワード", value=default_settings.instagram_password or "", type="password", key="account_resolve_password"
        )
        resolve_sessionid = st.text_input(
            "InstagramセッションID (sessionid)",
            value=default_settings.instagram_sessionid or "",
            type="password",
            key="account_resolve_sessionid",
        )

    uploaded_file = st.file_uploader("Excelファイルを選択", type=["xlsx"])
    if uploaded_file and st.button("取り込み実行"):
        try:
            rows = read_accounts_excel(uploaded_file.getvalue())
        except Exception as exc:  # noqa: BLE001
            st.error(f"ファイルの読み込み中にエラーが発生しました: {exc}")
        else:
            resolver = None
            if any(row.instagram_user_id is None for row in rows):
                username = resolve_username.strip() or None
                password = resolve_password or None
                sessionid = resolve_sessionid.strip() or None
                proxy_value = default_settings.instagram_proxy
                delay_range = _delay_range(default_settings)
                settings_path = default_settings.instagram_settings_path

                if not sessionid and (not username or not password):
                    st.error(
                        "instagram_user_id を自動取得するには Instagram のセッションID もしくはユーザー名/パスワードが必要です。"
                    )
                    st.stop()

                try:
                    client = login(
                        username=username,
                        password=password,
                        sessionid=sessionid,
                        proxy=proxy_value,
                        delay_range=delay_range,
                        settings_path=settings_path,
                    )
                except Exception as exc:  # noqa: BLE001
                    st.error(f"Instagramへのログインに失敗しました: {exc}")
                    st.stop()

                def _resolver(instagram_username: str) -> str:
                    return resolve_user_id(client, instagram_username)

                resolver = _resolver

            try:
                payloads = build_account_payloads(rows, resolver)
            except Exception as exc:  # noqa: BLE001
                st.error(f"アカウント情報の変換に失敗しました: {exc}")
            else:
                with session_scope() as session:
                    result = crud.upsert_accounts(session, payloads)
                st.success(f"{result.get('processed', 0)} 件のアカウントを処理しました。")

    with session_scope() as session:
        accounts = crud.list_accounts(session)

    if accounts:
        st.subheader("登録済みアカウント")
        for account in accounts:
            st.write(
                f"ブランドUUID: {account.brand_uuid} / Instagram ID: {account.instagram_user_id} / "
                f"ユーザー名: {account.instagram_username or '-'} / フォロワー数: {account.follower_count or '-'} / "
                f"公開設定: {'非公開' if account.is_private else '公開'}"
            )
    else:
        st.info("まだアカウントが登録されていません。")


elif page == "ニュース取得":
    st.header("Instagramニュース取得")
    st.write("登録済みアカウントの直近投稿を取得してデータベースに保存します。")

    with session_scope() as session:
        accounts: List = crud.list_accounts(session)

    public_accounts = [account for account in accounts if not account.is_private]

    if not public_accounts:
        st.warning("公開アカウントが登録されていません。is_private=False のアカウントを追加してください。")
        st.stop()

    default_settings = get_settings()

    username = st.text_input("Instagramユーザー名", value=default_settings.instagram_username or "")
    password = st.text_input("Instagramパスワード", type="password", value=default_settings.instagram_password or "")
    sessionid = st.text_input("InstagramセッションID (sessionid)", value=default_settings.instagram_sessionid or "", type="password")
    days = st.slider("取得する日数", min_value=1, max_value=30, value=7)

    proxy_value = default_settings.instagram_proxy
    delay_range = _delay_range(default_settings)
    settings_path = default_settings.instagram_settings_path

    option_map: Dict[str, object] = {str(account.brand_uuid): account for account in public_accounts}
    selected_keys = st.multiselect(
        "対象アカウント", options=list(option_map.keys()), format_func=lambda key: option_map[key].instagram_username or option_map[key].instagram_user_id
    )

    target_accounts = [option_map[key] for key in selected_keys] if selected_keys else public_accounts

    if st.button("ニュース取得実行"):
        username_val = username.strip() or None
        password_val = password or None
        sessionid_val = sessionid.strip() or None
        if not sessionid_val and (not username_val or not password_val):
            st.error("Instagramアカウントの認証情報を入力してください (セッションID または ユーザー名/パスワード)。")
            st.stop()

        with st.spinner("Instagramから投稿を取得中..."):
            try:
                client = login(
                    username=username_val,
                    password=password_val,
                    sessionid=sessionid_val,
                    proxy=proxy_value,
                    delay_range=delay_range,
                    settings_path=settings_path,
                )
            except Exception as exc:  # noqa: BLE001
                st.error(f"Instagramへのログインに失敗しました: {exc}")
                st.stop()

            total_posts = 0
            for account in target_accounts:
                try:
                    posts = list(fetch_recent_posts(client, account.instagram_user_id, account.brand_uuid, days=days))
                except Exception as exc:  # noqa: BLE001
                    st.error(
                        f"{account.instagram_username or account.instagram_user_id} の投稿取得でエラー: {exc}"
                    )
                    continue

                if not posts:
                    continue

                with session_scope() as session:
                    crud.bulk_insert_posts(session, posts)
                total_posts += len(posts)

            st.success(f"{total_posts} 件の投稿を保存しました。" if total_posts else "新しい投稿はありませんでした。")

    st.subheader("登録済みアカウント一覧")
    for account in accounts:
        st.write(
            f"ブランドUUID: {account.brand_uuid} / Instagram ID: {account.instagram_user_id} / "
            f"ユーザー名: {account.instagram_username or '-'}"
        )


elif page == "データ閲覧":
    st.header("データブラウザ")
    st.write("保存済みデータを一覧表示します。")

    post_limit = st.slider("表示する投稿件数", min_value=10, max_value=500, value=100, step=10)

    with session_scope() as session:
        accounts = crud.list_accounts(session)
        posts = crud.list_posts(session, limit=post_limit)
        news_batches = crud.list_news_batches(session)

    account_name_map = {account.brand_uuid: account.instagram_username for account in accounts}

    st.subheader("登録済みアカウント")
    if accounts:
        account_rows = [
            {
                "brand_uuid": str(account.brand_uuid),
                "instagram_user_id": account.instagram_user_id,
                "instagram_username": account.instagram_username,
                "follower_count": account.follower_count,
                "is_private": account.is_private,
                "created_at": account.created_at,
                "updated_at": account.updated_at,
            }
            for account in accounts
        ]
        st.dataframe(account_rows, width='stretch')
    else:
        st.info("登録済みアカウントがありません。")

    st.subheader("保存済み投稿")
    if posts:
        post_rows = [
            {
                "brand_uuid": str(post.brand_uuid),
                "instagram_media_id": post.instagram_media_id,
                "instagram_username": account_name_map.get(post.brand_uuid),
                "taken_at": post.taken_at,
                "like_count": post.like_count,
                "comment_count": post.comment_count,
                "media_type": post.media_type,
                "permalink": post.permalink,
                "summarized": post.summarized,
            }
            for post in posts
        ]
        st.dataframe(post_rows, width='stretch')
    else:
        st.info("保存済みの投稿がありません。")

    st.subheader("ニュースまとめ (バッチ)")
    if news_batches:
        batch_rows = [
            {
                "id": str(batch.id),
                "title": batch.title or "(無題)",
                "status": batch.status,
                "period": f"{batch.period_start} ~ {batch.period_end}",
                "post_count": len(batch.post_links),
                "updated_at": batch.updated_at,
            }
            for batch in news_batches
        ]
        st.dataframe(batch_rows, width='stretch')
    else:
        st.info("作成済みのニュースバッチはありません。")

    st.markdown("### ニュースバッチを作成")
    with st.form("create_news_batch_form"):
        today = datetime.today().date()
        period_value = st.date_input("対象期間", value=(today, today), key="create_batch_period")
        title = st.text_input("タイトル", key="create_batch_title")
        created_by = st.text_input("作成者", key="create_batch_author")
        draft = st.text_area("ドラフト本文", key="create_batch_draft", height=120)
        status = st.selectbox(
            "ステータス", options=["draft", "reviewed", "published"], key="create_batch_status"
        )
        create_submitted = st.form_submit_button("ニュースバッチを作成")

    if create_submitted:
        if isinstance(period_value, tuple):
            period_start, period_end = period_value
        else:
            period_start = period_end = period_value
        if period_start > period_end:
            st.error("期間の開始日は終了日より前である必要があります。")
        else:
            payload = NewsBatchCreatePayload(
                title=title or None,
                draft=draft or None,
                status=status,
                period_start=period_start,
                period_end=period_end,
                created_by=created_by or None,
            )
            with session_scope() as session:
                crud.create_news_batch(session, payload)
            st.success("ニュースバッチを作成しました。")
            st.experimental_rerun()

    if news_batches:
        st.markdown("### ニュースバッチを編集")
        batch_options = {str(batch.id): batch for batch in news_batches}

        def _format_batch(key: str) -> str:
            if not key:
                return "選択してください"
            batch = batch_options.get(key)
            if not batch:
                return key
            title_value = batch.title or "(無題)"
            return f"{title_value} / {batch.period_start}~{batch.period_end}"

        selected_batch_key = st.selectbox(
            "編集するバッチ",
            options=[""] + list(batch_options.keys()),
            format_func=_format_batch,
            key="edit_batch_select",
        )

        if selected_batch_key:
            batch = batch_options[selected_batch_key]

            with st.form(f"update_batch_{selected_batch_key}"):
                updated_title = st.text_input("タイトル", value=batch.title or "")
                updated_created_by = st.text_input("作成者", value=batch.created_by or "")
                updated_status = st.selectbox(
                    "ステータス",
                    options=["draft", "reviewed", "published"],
                    index=["draft", "reviewed", "published"].index(
                        batch.status if batch.status in {"draft", "reviewed", "published"} else "draft"
                    ),
                )
                updated_draft = st.text_area("ドラフト本文", value=batch.draft or "", height=160)
                save_batch = st.form_submit_button("バッチ情報を更新")

            if save_batch:
                payload = NewsBatchUpdatePayload(
                    title=updated_title or None,
                    draft=updated_draft or None,
                    status=updated_status,
                    created_by=updated_created_by or None,
                )
                with session_scope() as session:
                    crud.update_news_batch(session, UUID(selected_batch_key), payload)
                st.success("バッチ情報を更新しました。")
                st.experimental_rerun()

            start_dt = datetime.combine(batch.period_start, datetime.min.time()).replace(tzinfo=None)
            end_dt = datetime.combine(batch.period_end, datetime.max.time()).replace(tzinfo=None)
            with session_scope() as session:
                posts_in_period = crud.list_posts_between(session, start_dt, end_dt)

            current_post_ids = {link.post_id for link in batch.post_links}
            post_options = {
                post.id: f"{post.taken_at:%Y-%m-%d} | {account_name_map.get(post.brand_uuid) or '-'} | {post.caption or ''}"[:200]
                for post in posts_in_period
            }

            chosen_posts = st.multiselect(
                "バッチに含める投稿",
                options=list(post_options.keys()),
                default=list(current_post_ids),
                format_func=lambda pid: post_options.get(pid, str(pid)),
                key=f"batch_posts_{selected_batch_key}",
            )

            if st.button("投稿の関連付けを更新", key=f"update_batch_posts_{selected_batch_key}"):
                with session_scope() as session:
                    crud.set_news_batch_posts(session, UUID(selected_batch_key), chosen_posts)
                st.success("投稿の関連付けを更新しました。")
                st.experimental_rerun()

elif page == "自動ニュース生成":
    st.header("AI ニュース自動生成")
    settings = get_settings()

    with session_scope() as session:
        accounts = crud.list_accounts(session)

    if not accounts:
        st.warning("まずアカウントを登録してください。")
        st.stop()

    account_options = {str(acc.brand_uuid): acc for acc in accounts}
    selected_accounts = st.multiselect(
        "対象ブランド",
        options=list(account_options.keys()),
        format_func=lambda key: account_options[key].instagram_username or key,
    )

    col1, col2 = st.columns(2)
    with col1:
        period = st.date_input("対象期間", value=(datetime.today().date(), datetime.today().date()))
    with col2:
        similarity_threshold = st.slider("重複判定のしきい値", min_value=0.70, max_value=0.99, value=0.85, step=0.01)

    min_likes = st.number_input("最低いいね数 (任意)", min_value=0, value=0)
    created_by = st.text_input("作成者", value=settings.instagram_username or "")

    if "auto_batch_state" not in st.session_state:
        st.session_state.auto_batch_state = None

    generate = st.button("AIでニュース案を生成", type="primary")

    if generate:
        existing_state = st.session_state.auto_batch_state
        media_dir_value = existing_state.get("media_dir") if existing_state else None
        if media_dir_value:
            _cleanup_media_dir(Path(media_dir_value))

        if isinstance(period, tuple):
            start_date, end_date = period
        else:
            start_date = end_date = period
        start_dt = datetime.combine(start_date, datetime.min.time())
        end_dt = datetime.combine(end_date, datetime.max.time())

        with session_scope() as session:
            candidate_posts = crud.list_posts_between(session, start_dt, end_dt)

        if selected_accounts:
            target_uuids = {account_options[key].brand_uuid for key in selected_accounts}
            candidate_posts = [post for post in candidate_posts if post.brand_uuid in target_uuids]

        if min_likes > 0:
            candidate_posts = [post for post in candidate_posts if (post.like_count or 0) >= min_likes]

        if not candidate_posts:
            st.session_state.auto_batch_state = None
            st.warning("条件に一致する投稿が見つかりませんでした。")
            st.stop()

        kept_posts, duplicates = news_generation.deduplicate_posts(candidate_posts, similarity_threshold)

        try:
            structured_model = news_generation.generate_batch_content(kept_posts, duplicates, settings)
        except Exception as exc:  # noqa: BLE001
            st.session_state.auto_batch_state = None
            st.error(f"ニュース生成に失敗しました: {exc}")
            st.stop()

        draft_markdown = news_generation.format_draft_markdown(structured_model)
        media_dir, media_files = _download_media_assets(kept_posts)

        duplicate_rows = [
            {
                "media_id": record.source.instagram_media_id,
                "duplicate_of": record.duplicate_of.instagram_media_id,
                "similarity": round(record.similarity, 3),
                "brand": record.source.account.instagram_username if record.source.account else "-",
                "duplicate_brand": record.duplicate_of.account.instagram_username if record.duplicate_of.account else "-",
                "caption": (record.source.caption or "")[:120],
            }
            for record in duplicates
        ]

        previews = [
            {
                "id": post.id,
                "media_id": post.instagram_media_id,
                "brand_uuid": str(post.brand_uuid),
                "username": post.account.instagram_username if post.account else "",
                "taken_at": post.taken_at.isoformat() if post.taken_at else "",
                "caption": (post.caption or "")[:160],
                "like_count": post.like_count or 0,
                "media_url": post.media_url,
            }
            for post in kept_posts
        ]

        st.session_state.auto_batch_state = {
            "structured": structured_model.model_dump(),
            "draft": draft_markdown,
            "post_ids": [post.id for post in kept_posts],
            "period_start": start_date,
            "period_end": end_date,
            "duplicates": duplicate_rows,
            "post_previews": previews,
            "media_dir": str(media_dir) if media_dir else None,
            "media_files": media_files,
        }
        st.success("ニュース案を生成しました。内容を確認し、保存してください。")

    state = st.session_state.auto_batch_state
    if state:
        try:
            structured = news_generation.ConversationModel.model_validate(state["structured"])
        except ValidationError:
            structured = news_generation.ConversationModel.model_validate(state)
        draft_markdown = state["draft"]
        post_previews = state.get("post_previews", [])
        duplicate_rows = state.get("duplicates", [])

        st.markdown(f"### タイトル\n{structured.title or '(タイトルなし)'}")

        st.markdown("#### 会話プレビュー")
        for turn in structured.turns:
            st.markdown(f"**{turn.speaker}:** {turn.utterance}")

        if duplicate_rows:
            st.markdown("#### 除外された重複投稿")
            st.dataframe(duplicate_rows, width='stretch')

        if post_previews:
            st.markdown("#### 参照した投稿")
            st.dataframe(post_previews, width='stretch')

        media_files = state.get("media_files", [])
        if media_files:
            st.markdown("#### ダウンロード済み画像 (一時フォルダ)")
            for entry in media_files:
                st.image(entry["path"], caption=f"{entry['media_id']}" )

        st.markdown("#### ドラフト本文 (Markdown)")
        st.code(draft_markdown, language="markdown")

        override_title = st.text_input("保存時タイトル (任意)", value=structured.title, key="auto_batch_title")
        save_batch = st.button("ニュースバッチとして保存", type="primary", key="auto_batch_save")

        if save_batch:
            payload = NewsBatchCreatePayload(
                title=override_title or structured.title,
                draft=draft_markdown,
                status="draft",
                period_start=state["period_start"],
                period_end=state["period_end"],
                created_by=created_by or None,
            )
            with session_scope() as session:
                batch = crud.create_news_batch(session, payload)
                crud.set_news_batch_posts(session, batch.id, state["post_ids"])
            st.success("ニュースバッチを保存しました。データ閲覧タブから確認できます。")
            media_dir_value = state.get("media_dir")
            if media_dir_value:
                _cleanup_media_dir(Path(media_dir_value))
            st.session_state.auto_batch_state = None
