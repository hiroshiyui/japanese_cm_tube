#!/usr/bin/env python3
"""Local LLM (llama.cpp llama-server) text classifier for distinguishing official Japanese brand CMs from reuploads."""

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any

from pydantic import BaseModel, Field, ValidationError

DEFAULT_LLM_BASE_URL = "http://127.0.0.1:8080"

# Official verdicts lose confidence once more than this share of the video
# description is non-Japanese. Shorter descriptions are too small to judge.
MAX_NON_JAPANESE_SHARE = 0.5
MIN_DESCRIPTION_UNITS = 10

URL_PATTERN = re.compile(r"https?://\S+|www\.\S+|\S+@\S+|[\w-]+(?:\.[\w-]+)+(?:/\S*)?", re.ASCII)
KANA_PATTERN = re.compile(r"[\u3041-\u309f\u30a1-\u30fa\uff66-\uff9f]")
JAPANESE_PATTERN = re.compile(
    r"[\u3005\u3041-\u309f\u30a1-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff66-\uff9f]"
)
WORD_PATTERN = re.compile(r"[^\W\d_]+")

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
- Sample or fictional signals: the video is not a real advertisement but a sample,
  demo, portfolio piece, tutorial, practice work, or parody. Typical words: 作例,
  制作例, CMサンプル, サンプル動画, 素材試作, CM風, 自主制作, 作り方, or an ad for a
  made-up product or company (架空の商品, 架空の企業). Require clear evidence in the
  text. A short title, an empty description, or 自社CM (an ad for the uploader's own
  company) is not evidence of a sample.
- Related footage signals: the video is not the commercial itself but material about it,
  such as making-of or behind-the-scenes footage (メイキング, 撮影の裏側, 舞台裏,
  オフショット, NG集) or an interview with the cast or staff (インタビュー). Then
  is_jp_brand_official is false, even on the brand's own channel. A commercial that
  only uses an interview or testimonial style is still a commercial.

Judge what the video itself advertises, not only who uploaded it. If a video maker, ad
agency, or AI/video tool publishes a sample to show what it can produce,
is_jp_brand_official is false, even though the uploader is a real Japanese company.
Do not reject a video only because it was made with AI, or because a disclaimer says
that its characters or story are fictional (架空): a real company advertising its own
real product, service, or recruitment is still official.

Respond with a JSON object containing:
- is_jp_brand_official: true only if a Japanese company/brand's own official channel
  published this video as a commercial.
- is_reupload_or_compilation: true if it is a reupload, TV recording, or compilation.
- confidence: how sure you are of this judgment, from 0.0 (guess) to 1.0 (certain).
- reason: one short sentence.
"""


class TextClassification(BaseModel):
    is_jp_brand_official: bool
    is_reupload_or_compilation: bool
    # llama-server does not enforce numeric ranges, so the enum keeps output in 0.0-1.0.
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        json_schema_extra={"enum": [step / 20 for step in range(21)]},
    )
    reason: str


def non_japanese_share(text: str) -> float:
    """Return the non-Japanese share of text (0.0-1.0), ignoring URLs, digits, and symbols.

    Each Japanese character and each word in another script counts as one unit.
    Kanji without any kana is treated as Chinese. Text shorter than
    MIN_DESCRIPTION_UNITS returns 0.0.
    """
    text = URL_PATTERN.sub(" ", text)
    japanese = len(JAPANESE_PATTERN.findall(text))
    total = japanese + len(WORD_PATTERN.findall(JAPANESE_PATTERN.sub(" ", text)))
    if total < MIN_DESCRIPTION_UNITS:
        return 0.0
    if not KANA_PATTERN.search(text):
        return 1.0
    return 1.0 - japanese / total


def apply_language_penalty(
    text_result: TextClassification,
    description: str,
    max_share: float = MAX_NON_JAPANESE_SHARE,
) -> TextClassification:
    """Lower the confidence of an official verdict if the description is mostly non-Japanese.

    Non-official verdicts are left alone: foreign text supports them, and lowering
    their confidence would move clear rejections to review.
    """
    share = non_japanese_share(description)
    if not text_result.is_jp_brand_official or share <= max_share:
        return text_result
    return text_result.model_copy(
        update={
            "confidence": text_result.confidence * (1.0 - (share - max_share)),
            "reason": (
                f"{text_result.reason} [Confidence lowered: "
                f"description is {share:.0%} non-Japanese]"
            ),
        }
    )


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


class LocalCMClassifier:
    """Structured text-based CM classification via llama-server's OpenAI-compatible API."""

    def __init__(
        self,
        base_url: str | None = None,
        max_retries: int = 2,
        timeout: float = 300.0,
        max_non_japanese_share: float = MAX_NON_JAPANESE_SHARE,
        logger=None,
    ) -> None:
        self.base_url = (
            base_url or os.environ.get("LLM_BASE_URL") or DEFAULT_LLM_BASE_URL
        ).rstrip("/")
        self.max_retries = max_retries
        self.timeout = timeout
        self.max_non_japanese_share = max_non_japanese_share
        self.logger = logger

    def _chat(self, prompt: str) -> dict[str, Any]:
        """Send one chat completion constrained to the schema; return its first choice."""
        body = {
            "messages": [
                {"role": "system", "content": TEXT_SYSTEM_INSTRUCTION},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.0,
            "max_tokens": 1024,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "TextClassification",
                    "strict": True,
                    "schema": TextClassification.model_json_schema(),
                },
            },
        }
        request = urllib.request.Request(
            f"{self.base_url}/v1/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.load(response)["choices"][0]
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:500]
                last_error = RuntimeError(f"HTTP {exc.code}: {detail}")
                if exc.code < 500:
                    break
            except OSError as exc:
                last_error = exc
            if attempt < self.max_retries:
                time.sleep(2**attempt)
        raise RuntimeError(
            f"Local LLM call to {self.base_url} failed ({last_error}). "
            "Is llama-server running? Start it with `make start_llm_server`."
        ) from last_error

    def _needs_review(self, video_id: str, reason: str) -> TextClassification:
        """Build a zero-confidence result, which decide_classification maps to "review"."""
        if self.logger:
            self.logger.warning("Video %s sent to review: %s", video_id, reason)
        return TextClassification(
            is_jp_brand_official=False,
            is_reupload_or_compilation=False,
            confidence=0.0,
            reason=reason,
        )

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
        choice = self._chat(prompt)
        try:
            result = TextClassification.model_validate_json(choice["message"]["content"] or "")
        except ValidationError:
            return self._needs_review(
                payload["video_id"],
                f"Local LLM returned an invalid classification "
                f"(finish_reason: {choice.get('finish_reason')}).",
            )
        return apply_language_penalty(
            result, candidate.get("description", ""), self.max_non_japanese_share
        )
