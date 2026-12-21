#!/usr/bin/env python3
"""Gemini API classifier for distinguishing official Japanese brand CMs from reuploads."""

import json
import os
import time
from typing import Any

from google import genai
from google.genai import types
from pydantic import BaseModel, Field
import requests

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"

TEXT_SYSTEM_INSTRUCTION = """\
You evaluate YouTube videos and channels to decide whether a video is an official
commercial (TVCM, WebCM, brand movie) published by a Japanese company/brand's own
official channel, versus an unofficial reupload, TV recording, compilation, or spam.

Use these signals:
- Official signals: Japanese company/brand/agency name, corporate domain (.co.jp,
  brand domain) in channel/video description, consistent corporate branding,
  standard CM lengths (15s, 30s, 60s, or short WebCM).
- Unofficial/reupload signals: compilation terms (総集編, まとめ, CM集, 完全保存版,
  保存版), TV-recording/rip phrasing, HD-remaster claims by fan accounts, personal
  social/affiliate links instead of corporate sites, non-Japanese reuploaders.
- Set needs_thumbnail_check=true ONLY when text/channel signals are genuinely
  ambiguous (confidence roughly between 0.4 and 0.75).
- Always respond strictly using the requested JSON schema.
"""

THUMBNAIL_SYSTEM_INSTRUCTION = """\
You inspect a YouTube video thumbnail strictly as a SECONDARY risk signal for
whether a candidate Japanese CM video is an unofficial reupload/compilation.
Never assume text cards alone prove a video is unofficial (official campaigns,
collaborations, and Shorts also use text cards sometimes).

Rate risk_penalty from 0.0 (no risk) to 1.0 (very strong unofficial risk):
- Compilation/sensational clickbait overlays (e.g. 完全保存版, 神CM, 炎上, 衝撃,
  multi-panel collages): moderate risk_penalty (~0.35-0.65).
- Cross-language subtitle bars or third-party platform watermarks: high
  risk_penalty (~0.6-1.0).
- Clean brand visual (product, logo, talent still): low risk_penalty (~0.0-0.1).
Always respond strictly using the requested JSON schema.
"""


class TextClassification(BaseModel):
    is_jp_brand_official: bool
    is_reupload_or_compilation: bool
    confidence: float = Field(ge=0.0, le=1.0)
    needs_thumbnail_check: bool
    reason: str


class ThumbnailAssessment(BaseModel):
    has_compilation_or_clickbait_overlay: bool
    has_foreign_watermark_or_subs: bool
    is_clean_brand_visual: bool
    risk_penalty: float = Field(ge=0.0, le=1.0)
    reason: str


def decide_classification(
    text_result: TextClassification,
    thumb_result: ThumbnailAssessment | None = None,
    approve_threshold: float = 0.7,
) -> tuple[str, float, float, str]:
    """Combine text classification and optional thumbnail penalty into a decision.

    Returns (decision, adjusted_confidence, thumbnail_risk_penalty, combined_reason).
    Thumbnail assessment only acts as a confidence penalty/tie-breaker, never a
    sole rejection rule.
    """
    penalty = thumb_result.risk_penalty if thumb_result is not None else 0.0
    adjusted_confidence = max(0.0, min(1.0, text_result.confidence - penalty * 0.4))

    reasons = [text_result.reason]
    if thumb_result is not None:
        reasons.append(f"thumbnail(penalty={penalty:.2f}): {thumb_result.reason}")
    combined_reason = " | ".join(r for r in reasons if r)

    if (
        text_result.is_jp_brand_official
        and not text_result.is_reupload_or_compilation
        and adjusted_confidence >= approve_threshold
    ):
        return "approved", adjusted_confidence, penalty, combined_reason

    if (
        not text_result.is_jp_brand_official
        and text_result.is_reupload_or_compilation
        and text_result.confidence >= approve_threshold
    ):
        return "rejected", adjusted_confidence, penalty, combined_reason

    if not text_result.is_jp_brand_official and text_result.confidence >= 0.85:
        return "rejected", adjusted_confidence, penalty, combined_reason

    return "review", adjusted_confidence, penalty, combined_reason


def needs_thumbnail_check(
    text_result: TextClassification,
    low: float = 0.4,
    high: float = 0.75,
) -> bool:
    """Return True when text signals are ambiguous enough to justify checking the thumbnail."""
    return text_result.needs_thumbnail_check or (
        low <= text_result.confidence <= high
    )


class GeminiCMClassifier:
    """Wrapper around google-genai for structured CM classification."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        max_retries: int = 2,
        logger=None,
    ) -> None:
        resolved_key = api_key or os.environ.get("GEMINI_API_KEY")
        if not resolved_key:
            raise RuntimeError("Missing GEMINI_API_KEY environment variable!")
        self.client = genai.Client(api_key=resolved_key)
        self.model = model or os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
        self.max_retries = max_retries
        self.logger = logger

    def _generate_json(self, contents: Any, schema: type[BaseModel], system_instruction: str):
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self.client.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        temperature=0.0,
                        response_mime_type="application/json",
                        response_schema=schema,
                    ),
                )
                return schema.model_validate_json(response.text)
            except Exception as exc:
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(2**attempt)
        raise RuntimeError(
            f"Gemini call failed after {self.max_retries + 1} attempts: {last_error}"
        ) from last_error

    def classify_text(self, candidate: dict[str, Any]) -> TextClassification:
        payload = {
            "channel_id": candidate.get("channel_id", ""),
            "channel_title": candidate.get("channel_title", ""),
            "channel_custom_url": candidate.get("channel_custom_url", ""),
            "channel_country": candidate.get("channel_country", ""),
            "channel_description": candidate.get("channel_description", "")[:1500],
            "video_id": candidate.get("id", ""),
            "video_title": candidate.get("title", ""),
            "video_description": candidate.get("description", "")[:1500],
            "duration_seconds": candidate.get("duration_seconds"),
            "published_at": candidate.get("published_at", ""),
        }
        prompt = (
            "Evaluate the following YouTube video candidate:\n"
            + json.dumps(payload, ensure_ascii=False, indent=2)
        )
        return self._generate_json(prompt, TextClassification, TEXT_SYSTEM_INSTRUCTION)

    def _download_thumbnail(
        self,
        video_id: str,
        thumbnail_url: str | None = None,
    ) -> tuple[bytes, str] | None:
        urls: list[str] = []
        if thumbnail_url:
            urls.append(thumbnail_url)
        urls.extend(
            [
                f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg",
                f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            ]
        )
        seen: set[str] = set()
        for url in urls:
            if url in seen:
                continue
            seen.add(url)
            try:
                resp = requests.get(url, timeout=10)
                content_type = resp.headers.get("Content-Type", "").split(";")[0].strip()
                if resp.status_code == 200 and content_type.startswith("image/"):
                    return resp.content, content_type
            except requests.RequestException:
                continue
        return None

    def assess_thumbnail(
        self,
        video_id: str,
        thumbnail_url: str | None = None,
    ) -> ThumbnailAssessment | None:
        downloaded = self._download_thumbnail(video_id, thumbnail_url)
        if downloaded is None:
            if self.logger:
                self.logger.warning(
                    "Could not download thumbnail for '%s', skipping visual check.",
                    video_id,
                )
            return None

        image_bytes, mime_type = downloaded
        contents = [
            "Assess this YouTube video thumbnail as a secondary reupload/compilation risk signal.",
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
        ]
        try:
            return self._generate_json(
                contents,
                ThumbnailAssessment,
                THUMBNAIL_SYSTEM_INSTRUCTION,
            )
        except Exception as exc:
            if self.logger:
                self.logger.warning(
                    "Thumbnail check failed for '%s': %s",
                    video_id,
                    exc,
                )
            return None
