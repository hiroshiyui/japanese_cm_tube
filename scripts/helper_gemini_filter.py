#!/usr/bin/env python3
"""Gemini API text classifier for distinguishing official Japanese brand CMs from reuploads."""

import json
import os
import time
from typing import Any

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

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
- Always respond strictly using the requested JSON schema.
"""


class TextClassification(BaseModel):
    is_jp_brand_official: bool
    is_reupload_or_compilation: bool
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str


def decide_classification(
    text_result: TextClassification,
    approve_threshold: float = 0.7,
) -> tuple[str, float, str]:
    """Map a text classification result into (decision, confidence, reason)."""
    confidence = max(0.0, min(1.0, text_result.confidence))

    if (
        text_result.is_jp_brand_official
        and not text_result.is_reupload_or_compilation
        and confidence >= approve_threshold
    ):
        return "approved", confidence, text_result.reason

    if (
        not text_result.is_jp_brand_official
        and text_result.is_reupload_or_compilation
        and confidence >= approve_threshold
    ):
        return "rejected", confidence, text_result.reason

    if not text_result.is_jp_brand_official and confidence >= 0.85:
        return "rejected", confidence, text_result.reason

    return "review", confidence, text_result.reason


class GeminiCMClassifier:
    """Wrapper around google-genai for structured text-based CM classification."""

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
