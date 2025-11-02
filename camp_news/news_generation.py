from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Optional, Sequence

import numpy as np

from sentence_transformers import SentenceTransformer

from pydantic import BaseModel, Field, ValidationError

from .config import Settings
from .models import InstagramPost

logger = logging.getLogger(__name__)


@dataclass
class DuplicateRecord:
    source: InstagramPost
    duplicate_of: InstagramPost
    similarity: float


class ConversationTurn(BaseModel):
    speaker: str = Field(regex=r"^[AB]$")
    utterance: str


class ConversationModel(BaseModel):
    title: str
    turns: list[ConversationTurn]


def _post_to_text(post: InstagramPost) -> str:
    parts: list[str] = []
    if post.account and post.account.instagram_username:
        parts.append(f"Account: {post.account.instagram_username}")
    parts.append(f"Brand UUID: {post.brand_uuid}")
    if post.caption:
        parts.append(f"Caption: {post.caption}")
    if post.media_type:
        parts.append(f"Media type: {post.media_type}")
    if post.permalink:
        parts.append(f"Permalink: {post.permalink}")
    if post.taken_at:
        parts.append(f"Date: {post.taken_at.isoformat()}")
    return "\n".join(parts)


@lru_cache(maxsize=1)
def _get_embedder(model_name: str = "sentence-transformers/all-MiniLM-L6-v2") -> SentenceTransformer:
    logger.debug("Loading embedding model %s", model_name)
    return SentenceTransformer(model_name)


def deduplicate_posts(
    posts: Iterable[InstagramPost], similarity_threshold: float = 0.85
) -> tuple[list[InstagramPost], list[DuplicateRecord]]:
    posts = list(posts)
    if len(posts) <= 1:
        return posts, []

    embedder = _get_embedder()
    texts = [_post_to_text(post) for post in posts]
    embeddings = np.array(embedder.encode(texts, convert_to_numpy=True))
    norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
    embeddings = embeddings / np.clip(norms, a_min=1e-10, a_max=None)

    selected_indices: list[int] = []
    duplicates: list[DuplicateRecord] = []
    for idx, emb in enumerate(embeddings):
        keep = True
        for selected_idx in selected_indices:
            sim = float(np.dot(emb, embeddings[selected_idx]))
            if sim >= similarity_threshold:
                keep = False
                duplicates.append(
                    DuplicateRecord(
                        source=posts[idx],
                        duplicate_of=posts[selected_idx],
                        similarity=sim,
                    )
                )
                break
        if keep:
            selected_indices.append(idx)

    kept = [posts[i] for i in selected_indices]
    return kept, duplicates


def _build_prompt(posts: list[InstagramPost], duplicates: Sequence[DuplicateRecord]) -> str:
    sorted_posts = sorted(
        posts,
        key=lambda post: post.taken_at or datetime.min,
    )

    bullet_points: list[str] = []
    for idx, post in enumerate(sorted_posts, start=1):
        bullet_points.append(
            f"{idx}. ブランドUUID: {post.brand_uuid}\n"
            f"   アカウント: {post.account.instagram_username if post.account else '-'}\n"
            f"   投稿日: {post.taken_at:%Y-%m-%d}\n"
            f"   キャプション: {(post.caption or '-').strip()[:160]}\n"
            f"   画像URL: {post.media_url or '不明'}"
        )
    items = "\n".join(bullet_points)

    duplicate_lines = []
    for record in duplicates:
        source_brand = record.source.account.instagram_username if record.source.account else "-"
        target_brand = record.duplicate_of.account.instagram_username if record.duplicate_of.account else "-"
        duplicate_lines.append(
            f"- {record.source.instagram_media_id} (ブランド: {source_brand}, {record.source.taken_at:%Y-%m-%d}) は "
            f"{record.duplicate_of.instagram_media_id} (ブランド: {target_brand}, {record.duplicate_of.taken_at:%Y-%m-%d}) と"
            f" 類似度 {record.similarity:.2f} で続報扱い"
        )
    duplicate_section = "\n".join(duplicate_lines) if duplicate_lines else "なし"
    return (
        "あなたはキャンプブランドの広報担当Aと、聞き手Bの会話台本を作成する編集者です。\n"
        "Aは最新情報を紹介する役、Bは興味を持って質問する役です。\n"
        "以下のInstagram投稿と画像URLを参考に、投稿の日時順（古い順）に話題が自然につながるよう 2〜3ターンの会話を日本語で作成してください。必ずAから会話を開始してください。\n"
        "Aはブランドや商品の特徴に加え、画像から読み取れるディテール・雰囲気も折り込みながら説明してください。\n"
        "Bは気になった点を質問したり、キャンプでの活用イメージを膨らませる反応を返してください。\n"
        "重複リストに同じブランドの投稿がある場合は、Aが『前回の続報』『最新アップデート』であると明言し、Bも前回の話を思い出すような反応を入れてください。\n"
        "自然な会話の流れを意識し、日次の連載のように前後の話題をつなげてください。\n"
        "出力は必ず有効なJSONのみとし、次の形式を厳守してください:\n"
        "{\n"
        "  \"title\": string,\n"
        "  \"turns\": [\n"
        "    {\"speaker\": \"A\", \"utterance\": string},\n"
        "    {\"speaker\": \"B\", \"utterance\": string}, ...\n"
        "  ]\n"
        "}\n"
        "turns は2〜3個の発話で、スピーカーは必ずA/Bのいずれかにしてください。\n"
        "余計な説明や前置きは出力しないでください。\n"
        "---- 投稿情報 ----\n"
        f"{items}\n"
        "\n---- 類似のため除外した投稿 ----\n"
        f"{duplicate_section}\n"
    )


def _call_openai(prompt: str, settings: Settings) -> Optional[dict]:
    if not settings.openai_api_key:
        return None
    try:
        from openai import OpenAI

        client = OpenAI(api_key=settings.openai_api_key)
        try:
            result = client.responses.create(
                model="gpt-4o-mini",
                input=prompt,
                response_format={"type": "json_object"},
            )
        except TypeError:
            result = client.responses.create(
                model="gpt-4o-mini",
                input=prompt,
            )
        content = result.output[0].content[0].text  # type: ignore[attr-defined]
        return _coerce_json(content)
    except Exception as exc:  # noqa: BLE001
        logger.warning("OpenAI generation failed: %s", exc)
        return None


def _call_anthropic(prompt: str, settings: Settings) -> Optional[dict]:
    if not settings.anthropic_api_key:
        return None
    try:
        import anthropic

        client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
        response = client.messages.create(
            model="claude-3-5-sonnet-20240620",
            max_tokens=1500,
            system="You produce valid JSON only.",
            messages=[{"role": "user", "content": prompt}],
        )
        content = "".join(block.text for block in response.content if hasattr(block, "text"))
        return _coerce_json(content)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Anthropic generation failed: %s", exc)
        return None


def _call_gemini(prompt: str, settings: Settings) -> Optional[dict]:
    if not settings.google_api_key:
        return None
    try:
        import google.generativeai as genai

        genai.configure(api_key=settings.google_api_key)
        model = genai.GenerativeModel("gemini-1.5-flash")
        response = model.generate_content(prompt)
        text = "".join(part.text for part in response.parts if getattr(part, "text", None))
        return _coerce_json(text)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Gemini generation failed: %s", exc)
        return None


def _coerce_json(text: str) -> Optional[dict]:
    if not text:
        return None
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    candidate = text[start : end + 1]
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        return None


def generate_batch_content(
    posts: list[InstagramPost],
    duplicates: Sequence[DuplicateRecord],
    settings: Settings,
) -> ConversationModel:
    if not posts:
        raise ValueError("No posts provided for generation")

    prompt = _build_prompt(posts, duplicates)
    for generator in (_call_openai, _call_anthropic, _call_gemini):
        result = generator(prompt, settings)
        if result:
            try:
                return ConversationModel.model_validate(result)
            except ValidationError as exc:
                logger.warning("Structured output validation failed: %s", exc)
                continue

    raise RuntimeError(
        "LLM generation failed. Provide at least one API key for OpenAI / Anthropic / Google Gemini."
    )


def format_draft_markdown(structured: ConversationModel) -> str:
    title = structured.title
    lines: list[str] = []
    if title:
        lines.append(f"# {title}")
        lines.append("")

    for turn in structured.turns:
        lines.append(f"{turn.speaker}: {turn.utterance}")
        lines.append("")

    return "\n".join(lines).strip()
